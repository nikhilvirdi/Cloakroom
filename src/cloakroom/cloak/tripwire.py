"""Concrete outgoing tripwire and shared pipeline execution budgets."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from decimal import InvalidOperation
from typing import Final, NamedTuple, Protocol, runtime_checkable
from unicodedata import category, name

from cloakroom._privacy.canonicalizer import (
    _DECIMAL,
    CANONICAL_VERSION,
    Canonicalizer,
    _decimal_key,
    _unframe,
)
from cloakroom._privacy.encoding import _MAX_ENTRIES, _MAX_INVENTORY_BYTES
from cloakroom._privacy.presentation import measurement_projection
from cloakroom.canonical import _Number, parse_lossless_json
from cloakroom.cloak._spans import TextSpan
from cloakroom.cloak.content_filter import is_supported_media, validate_inline_data
from cloakroom.cloak.detectors import Detector
from cloakroom.cloak.gazetteer import Gazetteer
from cloakroom.cloak.policy import (
    _MAX_PLACEHOLDER_NUMBER,
    _PLACEHOLDER_RE,
    PolicyEvaluator,
)
from cloakroom.configuration.models import Entity, GazetteerAlias
from cloakroom.contracts import TripwireOutcome
from cloakroom.errors import PolicyError, PrivacyPipelineError, VaultError

_DEFAULT_MAX_AGGREGATE_NODES: Final[int] = 100_000
_DEFAULT_MAX_AGGREGATE_CHARS: Final[int] = 4_194_304
_DEFAULT_MAX_AGGREGATE_ENTITIES: Final[int] = 10_000
_DEFAULT_MAX_AGGREGATE_MATCHES: Final[int] = 10_000
_DEFAULT_MAX_CUSTOM_STEPS: Final[int] = 2_000_000


class _DictKeyMarker:
    """Private path-segment sentinel distinguishing JSON object keys from values."""

    __slots__ = ()


DICT_KEY_SENTINEL: Final[_DictKeyMarker] = _DictKeyMarker()

_NUMBER_TOKEN = re.compile(rf"(?<![\w.+-])_*(?P<number>{_DECIMAL})(?![^\W_]|\.[0-9]|_+[^\W_])")
_RIGHT_WORD = re.compile(r"\s+(\S+)")


def _sentence_delimiter(label: str) -> bool:
    return label.endswith(
        (
            "COMMA",
            "COLON",
            "SEMICOLON",
            "FULL STOP",
            "EXCLAMATION MARK",
            "QUESTION MARK",
            "ELLIPSIS",
        )
    )


def _measure_delimiter(char: str) -> bool:
    label = name(char, "")
    return (
        category(char) in {"Pc", "Pd", "Pe", "Pf", "Pi", "Ps"}
        or char in "*<>~\x60'\""
        or "QUOTATION MARK" in label
        or _sentence_delimiter(label)
    )


def _measure_edges(raw: str, *, from_right: bool) -> Iterator[tuple[int, int]]:
    """Yield intact units first, then alternatives at external delimiters."""
    yield 0, len(raw)
    edge = len(raw) if from_right else 0
    direction = -1 if from_right else 1
    while 0 <= edge + min(direction, 0) < len(raw):
        if not _measure_delimiter(raw[edge + min(direction, 0)]):
            break
        edge += direction
    if from_right and edge < len(raw):
        yield 0, edge
    elif not from_right and edge:
        yield edge, len(raw)

    # A quote or paired delimiter can separate a unit from adjacent prose.
    indices = range(edge - 1, -1, -1) if from_right else range(edge, len(raw))
    paired = {"Pe", "Pf"} if from_right else {"Ps", "Pi"}
    markup = ">" if from_right else "<"
    for index in indices:
        char = raw[index]
        label = name(char, "")
        if (
            category(char) not in paired
            and char not in ('"', "'", "\x60", markup)
            and "QUOTATION MARK" not in label
            and (char == "." or not _sentence_delimiter(label))
        ):
            continue
        if from_right:
            yield 0, index
        else:
            yield index + 1, len(raw)


class _ProtectionSnapshot(NamedTuple):
    state: tuple[str, int] | None
    gazetteer: Gazetteer | None
    bare: Mapping[bytes, tuple[Entity, str | None]]
    compounds: frozenset[tuple[Entity, str, bytes]]
    measure_words: int
    dates: Mapping[str, tuple[bytes, bytes] | None]


PipelinePath = tuple[str | int | _DictKeyMarker, ...]
SpanIntervals = tuple[tuple[int, int], ...]


class PipelineBudget:
    """Aggregate node, character, match, entity, and NFA-step budget for one pipeline call."""

    __slots__ = (
        "_chars_left",
        "_entities_left",
        "_matches_left",
        "_nodes_left",
        "step_budget",
    )

    def __init__(
        self,
        *,
        max_nodes: int = _DEFAULT_MAX_AGGREGATE_NODES,
        max_scan_chars: int = _DEFAULT_MAX_AGGREGATE_CHARS,
        max_entities: int = _DEFAULT_MAX_AGGREGATE_ENTITIES,
        max_scan_matches: int = _DEFAULT_MAX_AGGREGATE_MATCHES,
        max_custom_steps: int = _DEFAULT_MAX_CUSTOM_STEPS,
    ) -> None:
        for limit in (
            max_nodes,
            max_scan_chars,
            max_entities,
            max_scan_matches,
            max_custom_steps,
        ):
            if type(limit) is not int or limit < 1:
                raise PrivacyPipelineError() from None

        from cloakroom._privacy.custom_regex import StepBudget

        self._nodes_left = max_nodes
        self._chars_left = max_scan_chars
        self._entities_left = max_entities
        self._matches_left = max_scan_matches
        self.step_budget = StepBudget(max_custom_steps)

    @property
    def nodes_left(self) -> int:
        return self._nodes_left

    @property
    def chars_left(self) -> int:
        return self._chars_left

    def consume_node(self) -> None:
        self._nodes_left -= 1
        if self._nodes_left < 0:
            raise PrivacyPipelineError() from None

    def consume_chars(self, count: int) -> None:
        if count < 0:
            raise PrivacyPipelineError() from None
        self._chars_left -= count
        if self._chars_left < 0:
            raise PrivacyPipelineError() from None

    def consume_entity(self) -> None:
        self._entities_left -= 1
        if self._entities_left < 0:
            raise PrivacyPipelineError() from None

    def consume_match(self) -> None:
        self._matches_left -= 1
        if self._matches_left < 0:
            raise PrivacyPipelineError() from None


@runtime_checkable
class ProtectedVault(Protocol):
    """Narrow boundary for authenticated vault revision and protected-value inspection."""

    def current_state(self) -> tuple[str, int]: ...

    def protected_entries(
        self, *, max_entries: int, max_bytes: int
    ) -> tuple[str, int, tuple[tuple[Entity, bytes, bytes, int], ...]]: ...


def validate_verified_spans(text: str, spans: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """Validate sorted, non-overlapping gateway placeholder intervals within ``text``."""
    validated: list[tuple[int, int]] = []
    prev_end = 0
    n = len(text)
    for pair in spans:
        if len(pair) != 2:
            raise PrivacyPipelineError() from None
        start, end = pair
        if type(start) is not int or type(end) is not int or not prev_end <= start < end <= n:
            raise PrivacyPipelineError() from None
        token = _PLACEHOLDER_RE.fullmatch(text, start, end)
        if token is None or int(token.group(2)) > _MAX_PLACEHOLDER_NUMBER:
            raise PrivacyPipelineError() from None
        validated.append((start, end))
        prev_end = end
    return validated


def classify_span_overlap(start: int, end: int, verified_spans: Sequence[tuple[int, int]]) -> bool:
    """Return True if contained inside a verified span; fail closed on partial overlaps."""
    for p_start, p_end in verified_spans:
        if p_start <= start and end <= p_end:
            return True
        if start < p_end and p_start < end:
            raise PrivacyPipelineError() from None
    return False


class PayloadTripwire:
    """Final outgoing payload scanner against protected Gazetteer, active vault, and detectors."""

    def __init__(
        self,
        *,
        policy: PolicyEvaluator,
        gazetteer: Gazetteer | None = None,
        detector: Detector | None = None,
        vault: ProtectedVault | None = None,
        aliases: Sequence[GazetteerAlias] = (),
        policy_revision_provider: Callable[[], str] | None = None,
    ) -> None:
        if not isinstance(policy, PolicyEvaluator):
            raise PrivacyPipelineError() from None
        if gazetteer is not None and not isinstance(gazetteer, Gazetteer):
            raise PrivacyPipelineError() from None
        if detector is not None and type(detector) is not Detector:
            raise PrivacyPipelineError() from None
        if not isinstance(aliases, Sequence) or isinstance(aliases, (str, bytes)):
            raise PrivacyPipelineError() from None

        self._policy = policy
        self._gazetteer = gazetteer
        self._detector = detector
        self._vault = vault
        # Units and currencies are matching context, not standalone vaulted secrets.
        self._aliases = tuple(
            alias for alias in aliases if alias.entity not in {"AMOUNT", "QUANTITY"}
        )
        self._canonicalizer = Canonicalizer(aliases)
        self._alias_measure_words = max(
            (
                len(value.split())
                for alias in aliases
                if alias.entity in ("AMOUNT", "QUANTITY")
                for value in (alias.canonical, *alias.variants)
            ),
            default=1,
        )
        self._policy_revision_provider = policy_revision_provider
        self._cached = _ProtectionSnapshot(None, None, {}, frozenset(), 1, {})

    def _refresh_vault_cache(self, plan: ProtectedVault | None) -> _ProtectionSnapshot:
        vault = plan if plan is not None else self._vault
        if vault is None:
            return self._cached
        try:
            state = vault.current_state()
            cached = self._cached
            if plan is None and state == cached.state:
                return cached
            gen_id, rev, raw_entries = vault.protected_entries(
                max_entries=_MAX_ENTRIES, max_bytes=_MAX_INVENTORY_BYTES
            )
            strings: list[tuple[str, str]] = []
            bare: dict[bytes, tuple[Entity, str | None]] = {}
            compounds: set[tuple[Entity, str, bytes]] = set()
            measure_words = self._alias_measure_words
            dates: dict[str, tuple[bytes, bytes] | None] = {}
            for entity, canonical, raw, version in raw_entries:
                decoded = parse_lossless_json(raw)
                # Typed measurements must use their complete unit identity, including punctuation.
                if type(decoded) is str and (
                    entity not in ("AMOUNT", "QUANTITY") or version < CANONICAL_VERSION
                ):
                    strings.append((decoded, entity))
                if entity not in ("AMOUNT", "QUANTITY", "DATE"):
                    if type(decoded) is _Number:
                        strings.append((decoded.lexeme, entity))
                    continue
                if version < CANONICAL_VERSION:
                    continue
                _, typed = _unframe(canonical)
                if entity == "DATE":
                    if type(decoded) is not str:
                        raise PrivacyPipelineError() from None
                    previous = dates.setdefault(decoded, (typed, canonical))
                    if previous is None or previous[0] != typed:
                        dates[decoded] = None
                    iso = typed.decode("ascii")
                    if iso != decoded:
                        strings.append((iso, entity))
                else:
                    measure, decimal_key = _unframe(typed)
                    unit = measure.decode("utf-8")
                    spelling = (
                        decoded
                        if type(decoded) is str
                        else (decoded.lexeme if type(decoded) is _Number else "")
                    )
                    if (
                        _NUMBER_TOKEN.fullmatch(measurement_projection(spelling).text.strip())
                        is not None
                    ):
                        identity = entity, unit
                        if bare.setdefault(decimal_key, identity) != identity:
                            # Re-cloaking an ambiguous bare value cannot choose a unit or currency.
                            bare[decimal_key] = (entity, None)
                    if unit:
                        compounds.add((entity, unit, decimal_key))
                        measure_words = max(measure_words, len(unit.split()))

            vault_gaz = None
            if strings:
                vault_gaz = Gazetteer()
                vault_gaz.build(strings, aliases=self._aliases)
            checked = _ProtectionSnapshot(
                (gen_id, rev), vault_gaz, bare, frozenset(compounds), measure_words, dates
            )
            if plan is None:
                self._cached = checked
            return checked
        except Exception:
            if plan is None:
                self._cached = _ProtectionSnapshot(None, None, {}, frozenset(), 1, {})
        raise PrivacyPipelineError() from None

    def vault_scanner(
        self, budget: PipelineBudget, *, plan: ProtectedVault | None = None
    ) -> tuple[str | None, _VaultScanner]:
        snapshot = self._refresh_vault_cache(plan)
        return (
            snapshot.state[0] if snapshot.state is not None else None,
            _VaultScanner(self, snapshot, budget),
        )

    @staticmethod
    def _adjacent_measures(
        text: str, start: int, end: int, count: int, budget: PipelineBudget
    ) -> Iterator[tuple[str, int, int]]:
        right = end
        for _ in range(count):
            match = _RIGHT_WORD.match(text, right)
            if match is None:
                break
            right = match.end()
            budget.step_budget.consume(right - end)
            yield text[end:right].strip(), start, right

        left = start
        for _ in range(count):
            space_start = left
            while left > 0 and text[left - 1].isspace():
                budget.step_budget.consume()
                left -= 1
            if left == space_start:
                break
            while left > 0 and not text[left - 1].isspace():
                budget.step_budget.consume()
                left -= 1
            if left == 0 and text[0].isspace():
                break
            budget.step_budget.consume(start - left)
            yield text[left:start].strip(), left, end

    def _analytical_matches(
        self, text: str, snapshot: _ProtectionSnapshot, budget: PipelineBudget
    ) -> Iterator[TextSpan]:
        if not snapshot.bare and not snapshot.compounds:
            return
        projected = measurement_projection(text)
        for match in _NUMBER_TOKEN.finditer(projected.text):
            budget.consume_match()
            start, end = match.span("number")
            number = match["number"]
            try:
                key = _decimal_key(number)
            except (VaultError, InvalidOperation):
                raise PrivacyPipelineError() from None
            bare = snapshot.bare.get(key)
            if bare is not None:
                entity, unit = bare
                left, right = projected.source_span(start, end)
                yield TextSpan(text[left:right], entity, left, right, True, unit)
            if not snapshot.compounds:
                continue
            for raw, left, right in self._adjacent_measures(
                projected.text, start, end, snapshot.measure_words, budget
            ):
                from_right = left == start
                for entity in ("AMOUNT", "QUANTITY"):
                    for first, last in _measure_edges(raw, from_right=from_right):
                        budget.step_budget.consume(last - first + 1)
                        try:
                            unit = self._canonicalizer._measure(entity, raw[first:last])
                        except VaultError:
                            continue
                        if (entity, unit, key) in snapshot.compounds:
                            budget.consume_match()
                            candidate_left = left if from_right else left + first
                            candidate_right = right - (len(raw) - last) if from_right else right
                            candidate_left, candidate_right = projected.source_span(
                                candidate_left, candidate_right
                            )
                            yield TextSpan(
                                text[candidate_left:candidate_right],
                                entity,
                                candidate_left,
                                candidate_right,
                                True,
                                unit,
                            )
                            break

    def __call__(self, candidate_text: str) -> TripwireOutcome:
        """Scan an untrusted JSON candidate with zero placeholder exemptions."""
        return self.check(candidate_text)

    def check(
        self,
        candidate_text: str,
        *,
        expected_text: str | None = None,
        verified_spans: Mapping[PipelinePath, Sequence[tuple[int, int]]] | None = None,
        expected_policy_revision: str | None = None,
        expected_vault_generation_id: str | None = None,
        budget: PipelineBudget | None = None,
        plan: ProtectedVault | None = None,
        allow_media: bool = False,
    ) -> TripwireOutcome:
        """Verify candidate JSON (including dynamic keys) against Gazetteer, vault, and detectors."""
        if type(candidate_text) is not str:
            raise PrivacyPipelineError() from None

        if (
            expected_policy_revision is not None
            and self._policy_revision_provider is not None
            and self._policy_revision_provider() != expected_policy_revision
        ):
            raise PrivacyPipelineError() from None

        gaze = self._gazetteer
        gaze_revision = gaze.revision if gaze is not None else None
        active_budget = budget if budget is not None else PipelineBudget()
        snapshot = self._refresh_vault_cache(plan)
        start_gen = snapshot.state[0] if snapshot.state is not None else None
        if expected_vault_generation_id is not None and start_gen != expected_vault_generation_id:
            raise PrivacyPipelineError() from None

        try:
            raw_bytes = candidate_text.encode("utf-8")
            parsed = parse_lossless_json(raw_bytes)
        except (UnicodeError, PolicyError):
            raise PrivacyPipelineError() from None

        exemptions: Mapping[PipelinePath, Sequence[tuple[int, int]]]
        if expected_text is not None and candidate_text == expected_text and verified_spans:
            exemptions = verified_spans
        else:
            exemptions = {}

        hit = self._scan_tree(
            parsed,
            path=(),
            exemptions=exemptions,
            snapshot=snapshot,
            budget=active_budget,
            allow_media=allow_media,
        )

        # Re-verify generation and policy stability after traversal.
        if (
            expected_policy_revision is not None
            and self._policy_revision_provider is not None
            and self._policy_revision_provider() != expected_policy_revision
        ):
            raise PrivacyPipelineError() from None
        vault = plan if plan is not None else self._vault
        if vault is not None:
            try:
                end_state = vault.current_state()
            except Exception:
                raise PrivacyPipelineError() from None
            if end_state != snapshot.state:
                raise PrivacyPipelineError() from None

        if gaze is not None and gaze.revision != gaze_revision:
            raise PrivacyPipelineError() from None
        return TripwireOutcome.HIT if hit else TripwireOutcome.CLEAN

    def _scan_tree(
        self,
        node: object,
        *,
        path: PipelinePath,
        exemptions: Mapping[PipelinePath, Sequence[tuple[int, int]]],
        snapshot: _ProtectionSnapshot,
        budget: PipelineBudget,
        allow_media: bool,
    ) -> bool:
        budget.consume_node()

        if type(node) is dict:
            if allow_media and is_supported_media(node):
                return False
            for key, value in node.items():
                if type(key) is not str:
                    raise PrivacyPipelineError() from None
                if self._string_has_hit(
                    key,
                    verified=exemptions.get((*path, DICT_KEY_SENTINEL, key), ()),
                    snapshot=snapshot,
                    budget=budget,
                ):
                    return True
                if self._scan_tree(
                    value,
                    path=(*path, key),
                    exemptions=exemptions,
                    snapshot=snapshot,
                    budget=budget,
                    allow_media=allow_media,
                ):
                    return True
            return False

        if type(node) is list:
            return any(
                self._scan_tree(
                    item,
                    path=(*path, index),
                    exemptions=exemptions,
                    snapshot=snapshot,
                    budget=budget,
                    allow_media=allow_media,
                )
                for index, item in enumerate(node)
            )

        if type(node) is str:
            return self._string_has_hit(
                node,
                verified=exemptions.get(path, ()),
                snapshot=snapshot,
                budget=budget,
            )

        if type(node) in (_Number, int):
            return self._string_has_hit(
                node.lexeme if isinstance(node, _Number) else str(node),
                verified=(),
                snapshot=snapshot,
                budget=budget,
            )

        return False

    def _string_has_hit(
        self,
        text: str,
        *,
        verified: Sequence[tuple[int, int]],
        snapshot: _ProtectionSnapshot,
        budget: PipelineBudget,
    ) -> bool:
        validated_verified = validate_verified_spans(text, verified)
        if not text:
            return False
        budget.consume_chars(len(text))
        validate_inline_data(text, budget.consume_chars)

        if self._gazetteer is not None:
            for g_match in self._gazetteer.find_all(
                text, match_budget_consume=budget.consume_match
            ):
                classify_span_overlap(g_match.start, g_match.end, validated_verified)
                # A token can have the same spelling as a known original.
                return True

        if snapshot.gazetteer is not None:
            for v_match in snapshot.gazetteer.find_all(
                text, match_budget_consume=budget.consume_match
            ):
                classify_span_overlap(v_match.start, v_match.end, validated_verified)
                return True

        for match in self._analytical_matches(text, snapshot, budget):
            if not classify_span_overlap(match.start, match.end, validated_verified):
                return True

        if self._detector is not None:
            for detection in self._detector.detect_all(
                text,
                step_budget=budget.step_budget,
                match_budget_consume=budget.consume_match,
                should_mask=self._policy.should_mask,
            ):
                if not classify_span_overlap(detection.start, detection.end, validated_verified):
                    return True

        return False


class _VaultScanner:
    stage = "gazetteer"

    def __init__(
        self, tripwire: PayloadTripwire, snapshot: _ProtectionSnapshot, budget: PipelineBudget
    ) -> None:
        self._tripwire = tripwire
        self._snapshot = snapshot
        self._budget = budget

    @property
    def state(self) -> tuple[str, int] | None:
        return self._snapshot.state

    def date_identity(self, value: str) -> tuple[str, bytes] | None:
        dates = self._snapshot.dates
        if value not in dates:
            return None
        known = dates[value]
        if known is None or self._snapshot.state is None:
            raise PrivacyPipelineError() from None
        return self._snapshot.state[0], known[1]

    def scan(self, text: str, *, resolve: bool = True) -> Sequence[TextSpan]:
        gazetteer = self._snapshot.gazetteer
        spans = list(self._tripwire._analytical_matches(text, self._snapshot, self._budget))
        if gazetteer is not None:
            spans.extend(
                gazetteer.scan(
                    text, match_budget_consume=self._budget.consume_match, resolve=resolve
                )
            )
        return spans
