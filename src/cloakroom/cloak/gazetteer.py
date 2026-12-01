"""Aho-Corasick Gazetteer matcher with Unicode cluster span mapping and canonical aliases."""

from __future__ import annotations

import unicodedata
from bisect import bisect_right
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from typing import Final, NamedTuple, get_args
from uuid import uuid4

import ahocorasick_rs

from cloakroom._privacy.identity import _TITLE, _text_key, normalize_entity
from cloakroom.cloak._spans import TextSpan, resolve_overlaps
from cloakroom.configuration.models import Entity, GazetteerAlias, alias_bindings
from cloakroom.configuration.models import Gazetteer as GazetteerConfig
from cloakroom.errors import PrivacyPipelineError, VaultError

_VALID_ENTITIES: Final[frozenset[str]] = frozenset(get_args(Entity))
_TEXT_KEY_ENTITIES: Final[frozenset[str]] = frozenset({"PERSON", "ORG", "ADDR", "DATE", "AMOUNT"})
_DIGIT_ENTITIES: Final[frozenset[str]] = frozenset({"PHONE", "ACCT", "GOVID", "MED_ID"})
_DEFAULT_MAX_INPUT_CHARS: Final[int] = 1_048_576
_DEFAULT_MAX_SCAN_MATCHES: Final[int] = 10_000
_CHUNK_RAW_MATCH_LIMIT: Final[int] = 32_768
_MAX_CHUNK_STRIDE: Final[int] = 16_384
_MIN_CHUNK_STRIDE: Final[int] = 256
_MAX_PATTERN_CHARS: Final[int] = 4_194_304
_MAX_PATTERNS: Final[int] = 10_000
_MAX_STREAMING_NODES: Final[int] = 100_000
_DIGIT_SEPARATORS: Final[str] = "().-"


class GazetteerMatch(NamedTuple):
    """A matched gazetteer span within the scanned text."""

    value: str
    entity_type: str
    start: int
    end: int


def _has_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(ch) <= 0xDFFF for ch in text)


def _jamo_role(ch: str, *, compat: bool) -> str:
    """Classify Hangul Jamo or LV syllables so NFC/NFKC composing sequences stay in one cluster."""
    cp = ord(ch)
    if cp < 0x1100:
        return ""
    if 0x1100 <= cp <= 0x1112:
        return "L"
    if 0x1161 <= cp <= 0x1175:
        return "V"
    if 0x11A8 <= cp <= 0x11C2:
        return "T"
    if 0xAC00 <= cp <= 0xD7A3 and (cp - 0xAC00) % 28 == 0:
        return "LV"
    if compat and (0x3130 <= cp <= 0x318F or 0xFFA0 <= cp <= 0xFFDF or 0x3260 <= cp <= 0x327F):
        decomposed = unicodedata.normalize("NFKD", ch)
        if len(decomposed) == 1:
            dcp = ord(decomposed)
            if 0x1100 <= dcp <= 0x1112:
                return "L"
            if 0x1161 <= dcp <= 0x1175:
                return "V"
            if 0x11A8 <= dcp <= 0x11C2:
                return "T"
    return ""


def _iter_clusters(text: str, *, compat: bool = True) -> list[tuple[int, int]]:
    """Group base codepoints, composing Hangul Jamo, and combining marks into atomic clusters."""
    clusters: list[tuple[int, int]] = []
    length = len(text)
    index = 0
    while index < length:
        end = index + 1
        role = _jamo_role(text[index], compat=compat)
        if role == "L" and end < length and _jamo_role(text[end], compat=compat) == "V":
            end += 1
            if end < length and _jamo_role(text[end], compat=compat) == "T":
                end += 1
        elif role == "LV" and end < length and _jamo_role(text[end], compat=compat) == "T":
            end += 1
        while end < length and (
            unicodedata.category(text[end]).startswith("M")
            or (compat and text[end] in ("\uff9e", "\uff9f"))
        ):
            end += 1
        clusters.append((index, end))
        index = end
    return clusters


def _normalize_with_spans(
    text: str,
    transform: Callable[[str], str],
    *,
    collapse_ws: bool,
    compat: bool = True,
) -> tuple[str, list[int], list[int]]:
    """Transform ``text`` cluster-by-cluster while tracking exact ``[start, end)`` original indices."""
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []
    ws_start: int | None = None
    ws_end: int = 0

    for c_start, c_end in _iter_clusters(text, compat=compat):
        piece = transform(text[c_start:c_end])
        for nch in piece:
            if collapse_ws and nch.isspace():
                if chars:
                    if ws_start is None:
                        ws_start = c_start
                    ws_end = c_end
                continue
            if ws_start is not None:
                chars.append(" ")
                starts.append(ws_start)
                ends.append(ws_end)
                ws_start = None
            chars.append(nch)
            starts.append(c_start)
            ends.append(c_end)

    return "".join(chars), starts, ends


def _text_key_cluster(cluster: str) -> str:
    return unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", cluster).casefold())


def _nfc_cluster(cluster: str) -> str:
    return unicodedata.normalize("NFC", cluster)


def _nfc_casefold_cluster(cluster: str) -> str:
    return unicodedata.normalize("NFC", cluster.casefold())


def _project_digits(text: str) -> tuple[str, list[int], list[int]]:
    """Project decimal digits and leading ``+`` while mapping separators to span continuity."""
    chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []

    for idx, ch in enumerate(text):
        if ch == "+":
            chars.append("+")
            starts.append(idx)
            ends.append(idx + 1)
            continue
        digit = unicodedata.decimal(ch, None)
        if digit is not None:
            chars.append(str(digit))
            starts.append(idx)
            ends.append(idx + 1)
            continue
        if ch in _DIGIT_SEPARATORS or (ch.isspace() and ch not in "\r\n\v\f"):
            continue
        # Non-digit, non-separator character breaks interior numeric sequences cleanly.
        chars.append("\x00")
        starts.append(idx)
        ends.append(idx + 1)

    return "".join(chars), starts, ends


def _is_cluster_boundary(
    starts: Sequence[int], ends: Sequence[int], n_start: int, n_end: int
) -> bool:
    if n_start >= n_end or n_start < 0 or n_end > len(starts):
        return False
    if n_start > 0 and starts[n_start] == starts[n_start - 1]:
        return False
    return not (n_end < len(ends) and ends[n_end] == ends[n_end - 1])


def _has_valid_boundaries(text: str, start: int, end: int) -> bool:
    """Reject mid-word alphanumeric fragments or dangling combining marks while allowing delimiters."""
    if start < 0 or end > len(text) or start >= end:
        return False
    if unicodedata.category(text[start]).startswith("M"):
        return False
    if start > 0:
        prev_ch = text[start - 1]
        if text[start].isalnum() and prev_ch.isalnum():
            return False
        if text[start] == "+" and prev_ch.isdigit():
            return False
    if end < len(text):
        next_ch = text[end]
        if unicodedata.category(next_ch).startswith("M"):
            return False
        if text[end - 1].isalnum() and next_ch.isalnum():
            return False
    return True


def _is_canonical_digit_key(entity_type: str, key: str) -> bool:
    if not key:
        return False
    body = key[1:] if entity_type == "PHONE" and key.startswith("+") else key
    return bool(body) and body.isascii() and body.isdigit()


class _Bucket:
    """Compiled Aho-Corasick pattern table for one canonicalization regime."""

    __slots__ = (
        "_pattern_lengths",
        "_patterns",
        "_streaming_ac",
        "automaton",
        "targets_by_idx",
    )

    def __init__(self, mapping: dict[str, set[tuple[str, str]]]) -> None:
        patterns = tuple(mapping)
        self._patterns = patterns
        self.targets_by_idx = tuple(tuple(sorted(mapping[pattern])) for pattern in patterns)
        self._pattern_lengths = tuple(sorted({len(pattern) for pattern in patterns}))
        self._streaming_ac: (
            tuple[list[dict[str, int]], list[int], list[list[tuple[int, int]]], list[int]] | None
        ) = None
        # The default native heuristic can build an expensive DFA for a single long value.
        self.automaton = (
            ahocorasick_rs.AhoCorasick(
                list(patterns),
                matchkind=ahocorasick_rs.MatchKind.Standard,
                implementation=ahocorasick_rs.Implementation.ContiguousNFA,
            )
            if patterns
            else None
        )

    def iter_matches(
        self, haystack: str, *, remaining_hint: Callable[[], int]
    ) -> Iterator[tuple[int, int, int]]:
        """Yield raw overlapping matches with strict per-call memory and early-stop bounds."""
        automaton = self.automaton
        if automaton is None or not haystack:
            return

        n = len(haystack)
        eligible = bisect_right(self._pattern_lengths, n)
        if not eligible:
            return
        overlap = self._pattern_lengths[eligible - 1] - 1
        max_safe_window = _CHUNK_RAW_MATCH_LIMIT // eligible
        available_stride = max_safe_window - overlap
        if available_stride < _MIN_CHUNK_STRIDE:
            # Each feasible length matches at most once at each possible start.
            maximum_hits = sum(n - length + 1 for length in self._pattern_lengths[:eligible])
            if maximum_hits <= _CHUNK_RAW_MATCH_LIMIT:
                yield from automaton.find_matches_as_indexes(haystack, overlapping=True)
            else:
                yield from self._iter_streaming(haystack)
            return

        chunk_start = 0
        while chunk_start < n:
            hint = max(1, remaining_hint())
            stride = min(_MAX_CHUNK_STRIDE, available_stride, max(_MIN_CHUNK_STRIDE, hint * 64))
            chunk_end = min(n, chunk_start + stride)
            win_end = min(n, chunk_end + overlap)
            window = (
                haystack if chunk_start == 0 and win_end == n else haystack[chunk_start:win_end]
            )
            for pat_idx, rel_start, rel_end in automaton.find_matches_as_indexes(
                window, overlapping=True
            ):
                abs_start = chunk_start + rel_start
                if abs_start < chunk_end:
                    yield pat_idx, abs_start, chunk_start + rel_end
            chunk_start = chunk_end

    def _iter_streaming(self, haystack: str) -> Iterator[tuple[int, int, int]]:
        """Lazy O(1)-match-memory Aho-Corasick fallback for ultra-dense pattern overlap tables."""
        automaton = self._streaming_ac
        if automaton is None:
            nodes: list[dict[str, int]] = [{}]
            outs: list[list[tuple[int, int]]] = [[]]
            for pat_idx, pattern in enumerate(self._patterns):
                if len(pattern) > len(haystack):
                    continue
                cur = 0
                for ch in pattern:
                    nxt = nodes[cur].get(ch)
                    if nxt is None:
                        nxt = len(nodes)
                        if nxt >= _MAX_STREAMING_NODES:
                            raise PrivacyPipelineError() from None
                        nodes[cur][ch] = nxt
                        nodes.append({})
                        outs.append([])
                    cur = nxt
                outs[cur].append((pat_idx, len(pattern)))
            fail = [0] * len(nodes)
            output_links = [0] * len(nodes)
            queue: deque[int] = deque()
            for nxt in nodes[0].values():
                queue.append(nxt)
            while queue:
                state = queue.popleft()
                for ch, child in nodes[state].items():
                    queue.append(child)
                    fb = fail[state]
                    while fb and ch not in nodes[fb]:
                        fb = fail[fb]
                    fail[child] = nodes[fb].get(ch, 0)
                    suffix = fail[child]
                    output_links[child] = suffix if outs[suffix] else output_links[suffix]
            automaton = (nodes, fail, outs, output_links)
            if self._pattern_lengths and len(haystack) >= self._pattern_lengths[-1]:
                self._streaming_ac = automaton

        nodes, fail, outs, output_links = automaton
        state = 0
        for idx, ch in enumerate(haystack):
            nxt = nodes[state].get(ch)
            if nxt is not None:
                state = nxt
            else:
                while state and ch not in nodes[state]:
                    state = fail[state]
                state = nodes[state].get(ch, 0)
            output = state
            end_idx = idx + 1
            while output:
                for pat_idx, pat_len in outs[output]:
                    yield pat_idx, end_idx - pat_len, end_idx
                output = output_links[output]


class Gazetteer:
    """Aho-Corasick multi-pattern matcher honoring vault canonicalization and typed aliases."""

    stage: str = "gazetteer"

    def __init__(
        self,
        *,
        max_input_chars: int = _DEFAULT_MAX_INPUT_CHARS,
        max_scan_matches: int = _DEFAULT_MAX_SCAN_MATCHES,
    ) -> None:
        """Initialize an empty bounded gazetteer matcher."""
        if type(max_input_chars) is not int or max_input_chars < 1:
            raise PrivacyPipelineError() from None
        if type(max_scan_matches) is not int or max_scan_matches < 1:
            raise PrivacyPipelineError() from None
        self._max_input_chars = max_input_chars
        self._max_scan_matches = max_scan_matches
        self._snapshot = (uuid4().hex, tuple(_Bucket({}) for _ in range(5)))

    @classmethod
    def from_config(
        cls,
        config: GazetteerConfig,
        *,
        extra_entries: Sequence[tuple[str, str]] = (),
        max_input_chars: int = _DEFAULT_MAX_INPUT_CHARS,
        max_scan_matches: int = _DEFAULT_MAX_SCAN_MATCHES,
    ) -> Gazetteer:
        """Construct and build a ``Gazetteer`` from validated ``Gazetteer`` configuration."""
        if not isinstance(config, GazetteerConfig):
            raise PrivacyPipelineError() from None

        entries: list[tuple[str, str]] = []
        for name in config.personal_values.names:
            entries.append((name, "PERSON"))
        for address in config.personal_values.addresses:
            entries.append((address, "ADDR"))
        if config.personal_values.employer is not None:
            entries.append((config.personal_values.employer, "ORG"))
        for item in config.extra:
            entries.append((item.value, item.entity))
        entries.extend(extra_entries)

        gazetteer = cls(
            max_input_chars=max_input_chars,
            max_scan_matches=max_scan_matches,
        )
        gazetteer.build(entries, aliases=config.aliases)
        return gazetteer

    def build(
        self,
        entries: Sequence[tuple[str, str]],
        *,
        aliases: Sequence[GazetteerAlias] = (),
    ) -> None:
        """Compile Aho-Corasick buckets from configured values and typed aliases."""
        if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
            raise PrivacyPipelineError() from None
        if not isinstance(aliases, Sequence) or isinstance(aliases, (str, bytes)):
            raise PrivacyPipelineError() from None

        remaining = _MAX_PATTERNS - len(entries) - len(aliases)
        if remaining < 0:
            raise PrivacyPipelineError() from None
        chars = 0
        for group in aliases:
            if not isinstance(group, GazetteerAlias):
                raise PrivacyPipelineError() from None
            remaining -= len(group.variants)
            if remaining < 0:
                raise PrivacyPipelineError() from None
            chars += len(group.canonical) + sum(map(len, group.variants))
            if chars > _MAX_PATTERN_CHARS:
                raise PrivacyPipelineError() from None

        alias_map: dict[tuple[Entity, str], str] = {}
        if aliases:
            valid_aliases = False
            try:
                alias_map = alias_bindings(aliases)
                valid_aliases = True
            except ValueError:
                valid_aliases = False
            if not valid_aliases:
                raise PrivacyPipelineError() from None

        all_pairs: list[tuple[str, str]] = []
        for entry in entries:
            if (
                not isinstance(entry, Sequence)
                or isinstance(entry, (str, bytes))
                or len(entry) != 2
            ):
                raise PrivacyPipelineError() from None
            raw_value, entity_type = entry
            if type(raw_value) is not str or not raw_value.strip():
                raise PrivacyPipelineError() from None
            if type(entity_type) is not str or entity_type not in _VALID_ENTITIES:
                raise PrivacyPipelineError() from None
            chars += len(raw_value)
            if chars > _MAX_PATTERN_CHARS:
                raise PrivacyPipelineError() from None
            all_pairs.append((raw_value, entity_type))

        for group in aliases:
            all_pairs.append((group.canonical, group.entity))
            for variant in group.variants:
                all_pairs.append((variant, group.entity))

        text_key_map: dict[str, set[tuple[str, str]]] = {}
        quantity_map: dict[str, set[tuple[str, str]]] = {}
        email_map: dict[str, set[tuple[str, str]]] = {}
        digit_map: dict[str, set[tuple[str, str]]] = {}
        exact_map: dict[str, set[tuple[str, str]]] = {}

        for raw_value, entity_type in all_pairs:
            normalized: str | None = None
            try:
                normalized = normalize_entity(entity_type, raw_value)
            except VaultError:
                normalized = None
            if normalized is None or not normalized or _has_surrogate(raw_value):
                raise PrivacyPipelineError() from None

            canonical = alias_map.get((entity_type, normalized), normalized)  # type: ignore[arg-type]

            if entity_type in _TEXT_KEY_ENTITIES:
                text_key_map.setdefault(normalized, set()).add((entity_type, canonical))
                if entity_type == "PERSON":
                    full_text_key = _text_key(raw_value)
                    if full_text_key != normalized and _TITLE.match(full_text_key):
                        text_key_map.setdefault(full_text_key, set()).add((entity_type, canonical))
            elif entity_type == "QUANTITY":
                quantity_map.setdefault(normalized, set()).add((entity_type, normalized))
            elif entity_type == "EMAIL":
                lowered_email = unicodedata.normalize("NFC", normalized.casefold())
                email_map.setdefault(lowered_email, set()).add((entity_type, normalized))
            elif entity_type in _DIGIT_ENTITIES and _is_canonical_digit_key(
                entity_type, normalized
            ):
                digit_map.setdefault(normalized, set()).add((entity_type, normalized))
            else:
                exact_map.setdefault(raw_value, set()).add((entity_type, normalized))
                if normalized != raw_value:
                    exact_map.setdefault(normalized, set()).add((entity_type, normalized))

        maps = (text_key_map, quantity_map, email_map, digit_map, exact_map)
        if sum(len(key) for mapping in maps for key in mapping) > _MAX_PATTERN_CHARS:
            raise PrivacyPipelineError() from None
        buckets = tuple(_Bucket(mapping) for mapping in maps)
        # A scan holds a single snapshot while a replacement is being built.
        self._snapshot = (uuid4().hex, buckets)

    @property
    def revision(self) -> str:
        return self._snapshot[0]

    @property
    def max_scan_matches(self) -> int:
        """Maximum accepted matches permitted per scan."""
        return self._max_scan_matches

    def find_all(
        self,
        text: str,
        *,
        match_budget_consume: Callable[[], None] | None = None,
        resolve: bool = True,
    ) -> list[GazetteerMatch]:
        """Find all non-overlapping canonical gazetteer spans in ``text``."""
        if type(text) is not str:
            raise PrivacyPipelineError() from None
        if len(text) > self._max_input_chars or _has_surrogate(text):
            raise PrivacyPipelineError() from None
        _, buckets = self._snapshot
        if not text or not any(bucket.automaton is not None for bucket in buckets):
            return []
        text_bucket, quantity_bucket, email_bucket, digit_bucket, exact_bucket = buckets

        matches: list[GazetteerMatch] = []
        remaining = self._max_scan_matches
        raw_remaining = max(self._max_scan_matches * 128, self._max_input_chars)

        def _consume_budget() -> None:
            nonlocal remaining
            remaining -= 1
            if remaining < 0:
                raise PrivacyPipelineError() from None
            if match_budget_consume is not None:
                match_budget_consume()

        def _consume_raw_budget() -> None:
            nonlocal raw_remaining
            raw_remaining -= 1
            if raw_remaining < 0:
                raise PrivacyPipelineError() from None

        def _get_remaining() -> int:
            return remaining

        if text_bucket.automaton is not None:
            norm, starts, ends = _normalize_with_spans(
                text, _text_key_cluster, collapse_ws=True, compat=True
            )
            self._collect_bucket_matches(
                text=text,
                norm=norm,
                starts=starts,
                ends=ends,
                bucket=text_bucket,
                matches=matches,
                consume_budget=_consume_budget,
                consume_raw_budget=_consume_raw_budget,
                get_remaining=_get_remaining,
                verify=None,
            )

        if quantity_bucket.automaton is not None:
            norm, starts, ends = _normalize_with_spans(
                text, _nfc_cluster, collapse_ws=True, compat=False
            )
            self._collect_bucket_matches(
                text=text,
                norm=norm,
                starts=starts,
                ends=ends,
                bucket=quantity_bucket,
                matches=matches,
                consume_budget=_consume_budget,
                consume_raw_budget=_consume_raw_budget,
                get_remaining=_get_remaining,
                verify=_verify_normalized_equal,
            )

        if email_bucket.automaton is not None:
            norm, starts, ends = _normalize_with_spans(
                text, _nfc_casefold_cluster, collapse_ws=False, compat=False
            )
            self._collect_bucket_matches(
                text=text,
                norm=norm,
                starts=starts,
                ends=ends,
                bucket=email_bucket,
                matches=matches,
                consume_budget=_consume_budget,
                consume_raw_budget=_consume_raw_budget,
                get_remaining=_get_remaining,
                verify=_verify_normalized_equal,
            )

        if digit_bucket.automaton is not None:
            norm, starts, ends = _project_digits(text)
            self._collect_bucket_matches(
                text=text,
                norm=norm,
                starts=starts,
                ends=ends,
                bucket=digit_bucket,
                matches=matches,
                consume_budget=_consume_budget,
                consume_raw_budget=_consume_raw_budget,
                get_remaining=_get_remaining,
                verify=_verify_normalized_equal,
            )

        if exact_bucket.automaton is not None:
            self._collect_exact_matches(
                text=text,
                bucket=exact_bucket,
                matches=matches,
                consume_budget=_consume_budget,
                consume_raw_budget=_consume_raw_budget,
                get_remaining=_get_remaining,
            )

        return resolve_overlaps(matches) if resolve else matches

    def scan(
        self,
        text: str,
        *,
        match_budget_consume: Callable[[], None] | None = None,
        resolve: bool = True,
    ) -> list[TextSpan]:
        """Expose ``find_all`` through the ``TextScanner`` pipeline protocol with explicit policy."""
        return [
            TextSpan(
                value=match.value,
                entity_type=match.entity_type,
                start=match.start,
                end=match.end,
                explicit=True,
            )
            for match in self.find_all(
                text, match_budget_consume=match_budget_consume, resolve=resolve
            )
        ]

    @staticmethod
    def _collect_bucket_matches(
        *,
        text: str,
        norm: str,
        starts: list[int],
        ends: list[int],
        bucket: _Bucket,
        matches: list[GazetteerMatch],
        consume_budget: Callable[[], None],
        consume_raw_budget: Callable[[], None],
        get_remaining: Callable[[], int],
        verify: Callable[[str, str, str], bool] | None,
    ) -> None:
        if bucket.automaton is None or not norm:
            return
        for pat_idx, n_start, n_end in bucket.iter_matches(norm, remaining_hint=get_remaining):
            consume_raw_budget()
            if not _is_cluster_boundary(starts, ends, n_start, n_end):
                continue
            orig_start = starts[n_start]
            orig_end = ends[n_end - 1]
            if not _has_valid_boundaries(text, orig_start, orig_end):
                continue
            slice_value = text[orig_start:orig_end]
            for entity_type, target_norm in bucket.targets_by_idx[pat_idx]:
                if verify is not None and not verify(entity_type, slice_value, target_norm):
                    continue
                consume_budget()
                matches.append(
                    GazetteerMatch(
                        value=slice_value,
                        entity_type=entity_type,
                        start=orig_start,
                        end=orig_end,
                    )
                )

    @staticmethod
    def _collect_exact_matches(
        *,
        text: str,
        bucket: _Bucket,
        matches: list[GazetteerMatch],
        consume_budget: Callable[[], None],
        consume_raw_budget: Callable[[], None],
        get_remaining: Callable[[], int],
    ) -> None:
        if bucket.automaton is None:
            return
        for pat_idx, orig_start, orig_end in bucket.iter_matches(
            text, remaining_hint=get_remaining
        ):
            consume_raw_budget()
            if not _has_valid_boundaries(text, orig_start, orig_end):
                continue
            slice_value = text[orig_start:orig_end]
            for entity_type, _ in bucket.targets_by_idx[pat_idx]:
                consume_budget()
                matches.append(
                    GazetteerMatch(
                        value=slice_value,
                        entity_type=entity_type,
                        start=orig_start,
                        end=orig_end,
                    )
                )


def _verify_normalized_equal(entity_type: str, slice_value: str, expected_norm: str) -> bool:
    try:
        return normalize_entity(entity_type, slice_value) == expected_norm
    except VaultError:
        return False
