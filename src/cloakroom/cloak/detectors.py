"""Built-in identifier detectors, checksum validators, and bounded custom regex execution.

Provides deterministic, linear-time detection for structured identifiers
(Aadhaar, payment cards, PAN, IFSC, email, phone, and known secret formats)
plus bounded Thompson/Pike NFA execution for custom regular-expression rules.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Final, NamedTuple, get_args

from cloakroom._privacy.custom_regex import BoundedRegex, StepBudget
from cloakroom.cloak._spans import resolve_overlaps
from cloakroom.configuration.models import MAX_CUSTOM_DETECTORS, Entity
from cloakroom.errors import PrivacyPipelineError

_DEFAULT_MAX_INPUT_CHARS: Final[int] = 1_048_576
_DEFAULT_MAX_SCAN_MATCHES: Final[int] = 10_000
_DEFAULT_MAX_CUSTOM_PATTERN_CHARS: Final[int] = 512
_DEFAULT_MAX_CUSTOM_STATES: Final[int] = 256
_DEFAULT_MAX_CUSTOM_STEPS: Final[int] = 2_000_000
_VALID_ENTITIES: Final[frozenset[str]] = frozenset(get_args(Entity))

# Verhoeff multiplication table (d) and permutation table (p) for 12-digit Aadhaar.
_VERHOEFF_D: Final[tuple[tuple[int, ...], ...]] = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)

_VERHOEFF_P: Final[tuple[tuple[int, ...], ...]] = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)

_GENERIC_SECRET_PREFIXES: Final[frozenset[str]] = frozenset({"api", "token", "key", "secret"})
_MIN_GENERIC_SINGLE_TOKEN_LEN: Final[int] = 20


class Detection(NamedTuple):
    """A detected identifier span within the scanned text."""

    value: str
    entity_type: str
    start: int
    end: int


class _ScanBudget:
    """Bounded counter for total regex candidate matches in one scan."""

    __slots__ = ("consumed", "remaining")

    def __init__(self, limit: int) -> None:
        self.consumed = 0
        self.remaining = limit

    def consume(self) -> None:
        if self.remaining <= 0:
            raise PrivacyPipelineError() from None
        self.remaining -= 1
        self.consumed += 1


def _validate_verhoeff(digits: str) -> bool:
    """Validate a 12-digit ASCII Aadhaar string using the Verhoeff checksum."""
    if not digits.isascii() or not digits.isdigit() or len(digits) != 12:
        return False
    if digits.strip("0") == "":
        return False

    checksum = 0
    for index, digit in enumerate(reversed(digits)):
        checksum = _VERHOEFF_D[checksum][_VERHOEFF_P[index % 8][int(digit)]]
    return checksum == 0


def _validate_luhn(digits: str) -> bool:
    """Validate a 13-19 digit ASCII card number using the Luhn checksum."""
    if not digits.isascii() or not digits.isdigit() or not 13 <= len(digits) <= 19:
        return False
    if digits.strip("0") == "":
        return False

    total = 0
    for index, digit in enumerate(reversed(digits)):
        value = int(digit)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def _resolve_overlaps(detections: Sequence[Detection]) -> list[Detection]:
    """Select non-overlapping detections in O(M log M), failing closed on partial overlaps."""
    return resolve_overlaps(detections)


def _qualifies_generic_secret(body: str) -> bool:
    """Distinguish generic secret bodies from lowercase snake/kebab-case code identifiers."""
    has_lower = False
    has_upper = False
    run = 0
    for ch in body:
        if ch.isdigit():
            return True
        if ch in "-_":
            run = 0
            continue
        run += 1
        if run >= _MIN_GENERIC_SINGLE_TOKEN_LEN:
            return True
        if ch.islower():
            if has_upper:
                return True
            has_lower = True
        else:
            if has_lower:
                return True
            has_upper = True
    return False


def _match_secret(match: re.Match[str]) -> Detection | None:
    prefix = match.group("prefix")
    if prefix is not None and prefix.lower() in _GENERIC_SECRET_PREFIXES:
        body = match.group("body") or ""
        if not _qualifies_generic_secret(body):
            return None
    return Detection(match.group(), "SECRET", match.start(), match.end())


def _match_email(match: re.Match[str]) -> Detection | None:
    value = match.group()
    local, _, domain = value.partition("@")
    if value.isascii() and len(local) <= 64 and len(domain) <= 253:
        return Detection(value, "EMAIL", match.start(), match.end())
    return None


def _match_card(match: re.Match[str]) -> Detection | None:
    value = match.group()
    digits = value.replace(" ", "").replace("-", "")
    if _validate_luhn(digits):
        return Detection(value, "ACCT", match.start(), match.end())
    return None


def _match_aadhaar(match: re.Match[str]) -> Detection | None:
    value = match.group()
    digits = value.replace(" ", "").replace("-", "")
    if _validate_verhoeff(digits):
        return Detection(value, "GOVID", match.start(), match.end())
    return None


def _match_intl_phone(match: re.Match[str]) -> Detection | None:
    value = match.group()
    digits = "".join(ch for ch in value if ch.isdigit())
    if (
        digits.isascii()
        and 8 <= len(digits) <= 15
        and (len(digits) >= 10 or any(ch in value for ch in " -()"))
    ):
        return Detection(value, "PHONE", match.start(), match.end())
    return None


def _simple_matcher(entity_type: str) -> Callable[[re.Match[str]], Detection | None]:
    def _match(match: re.Match[str]) -> Detection:
        return Detection(match.group(), entity_type, match.start(), match.end())

    return _match


_Matcher = Callable[[re.Match[str]], Detection | None]


class Detector:
    """Deterministic pattern-based detector with checksum validation and bounded work."""

    _PAN_PATTERN: Final[re.Pattern[str]] = re.compile(
        r"(?<![A-Za-z0-9])[A-Z]{5}[0-9]{4}[A-Z](?![A-Za-z0-9])"
    )
    _IFSC_PATTERN: Final[re.Pattern[str]] = re.compile(
        r"(?<![A-Za-z0-9])[A-Z]{4}0[A-Z0-9]{6}(?![A-Za-z0-9])"
    )
    _EMAIL_PATTERN: Final[re.Pattern[str]] = re.compile(
        r"(?<![A-Za-z0-9._%+-])"
        r"[A-Za-z0-9]+(?:[._%+-][A-Za-z0-9]+)*"
        r"@"
        r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*(?:\.[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)*"
        r"\.[A-Za-z]{2,24}"
        r"(?![A-Za-z0-9_%+-]|\.[A-Za-z0-9])"
    )
    _INDIAN_PHONE_PATTERN: Final[re.Pattern[str]] = re.compile(
        r"(?<![A-Za-z0-9+])"
        r"(?:\(\+91\)[ -]?|\+91[ -]?)?"
        r"[6-9](?:[0-9]{9}|[0-9]{4}[ -][0-9]{5}|[0-9]{2}[ -][0-9]{3}[ -][0-9]{4}|[0-9]{3}[ -][0-9]{6})"
        r"(?![A-Za-z0-9]|-[0-9])"
    )
    _INTL_PHONE_PATTERN: Final[re.Pattern[str]] = re.compile(
        r"(?<![A-Za-z0-9+.])"
        r"\+[1-9](?:[ -]?\([0-9]{2,4}\))?(?:[ -]?[0-9]){7,14}"
        r"(?![A-Za-z0-9]|[ -][0-9]|\.[0-9])"
    )
    _AADHAAR_PATTERN: Final[re.Pattern[str]] = re.compile(
        r"(?<![A-Za-z0-9])"
        r"(?:[0-9]{12}(?![A-Za-z0-9]|-[0-9])|[0-9]{4}(?:[ -][0-9]{4}){2}(?![A-Za-z0-9]|[ -][0-9]))"
    )
    _CARD_PATTERN: Final[re.Pattern[str]] = re.compile(
        r"(?<![A-Za-z0-9])"
        r"(?:[0-9]{13,19}|[0-9]{4}[ -][0-9]{6}[ -][0-9]{4,5}|[0-9]{4}(?:[ -][0-9]{4}){2,3}(?:[ -][0-9]{1,4})?)"
        r"(?![A-Za-z0-9]|[ -][0-9])"
    )
    _API_KEY_PATTERN: Final[re.Pattern[str]] = re.compile(
        r"(?<![A-Za-z0-9])"
        r"(?:"
        r"(?P<prefix>sk|pk|rk|api|token|key|secret)(?:[-_][A-Za-z0-9]{1,20}){0,2}[-_](?P<body>[A-Za-z0-9_-]{20,})"
        r"|(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"
        r"|github_pat_[A-Za-z0-9_]{20,}"
        r"|xox[baprs]-[A-Za-z0-9-]{20,}"
        r"|AKIA[0-9A-Z]{16}"
        r"|ASIA[0-9A-Z]{16}"
        r"|AIza[0-9A-Za-z_-]{35}"
        r")"
        r"(?![A-Za-z0-9_-])",
        re.IGNORECASE,
    )

    _PIPELINE: Final[tuple[tuple[re.Pattern[str], _Matcher], ...]] = (
        (_API_KEY_PATTERN, _match_secret),
        (_EMAIL_PATTERN, _match_email),
        (_PAN_PATTERN, _simple_matcher("GOVID")),
        (_IFSC_PATTERN, _simple_matcher("ACCT")),
        (_CARD_PATTERN, _match_card),
        (_AADHAAR_PATTERN, _match_aadhaar),
        (_INDIAN_PHONE_PATTERN, _simple_matcher("PHONE")),
        (_INTL_PHONE_PATTERN, _match_intl_phone),
    )

    def __init__(
        self,
        *,
        custom_patterns: Sequence[tuple[str, str, str]] | None = None,
        max_input_chars: int = _DEFAULT_MAX_INPUT_CHARS,
        max_scan_matches: int = _DEFAULT_MAX_SCAN_MATCHES,
        max_custom_pattern_chars: int = _DEFAULT_MAX_CUSTOM_PATTERN_CHARS,
        max_custom_states: int = _DEFAULT_MAX_CUSTOM_STATES,
        max_custom_steps: int = _DEFAULT_MAX_CUSTOM_STEPS,
    ) -> None:
        """Initialize built-in detectors and optional bounded custom regex rules."""
        for limit in (
            max_input_chars,
            max_scan_matches,
            max_custom_pattern_chars,
            max_custom_states,
            max_custom_steps,
        ):
            if type(limit) is not int or limit < 1:
                raise PrivacyPipelineError() from None

        compiled_custom: list[tuple[str, BoundedRegex]] = []
        rules: list[tuple[str, str, str]] = []
        if custom_patterns is not None:
            if not isinstance(custom_patterns, Sequence) or isinstance(
                custom_patterns, (str, bytes)
            ):
                raise PrivacyPipelineError() from None
            if len(custom_patterns) > MAX_CUSTOM_DETECTORS:
                raise PrivacyPipelineError() from None
            for entry in custom_patterns:
                if (
                    not isinstance(entry, Sequence)
                    or isinstance(entry, (str, bytes))
                    or len(entry) != 3
                ):
                    raise PrivacyPipelineError() from None
                name, entity, pattern = entry
                if type(name) is not str or not name.strip():
                    raise PrivacyPipelineError() from None
                if type(entity) is not str or entity not in _VALID_ENTITIES:
                    raise PrivacyPipelineError() from None
                compiled = BoundedRegex(
                    pattern,
                    max_pattern_chars=max_custom_pattern_chars,
                    max_states=max_custom_states,
                )
                compiled_custom.append((entity, compiled))
                rules.append((name, entity, pattern))

        self._max_input_chars = max_input_chars
        self._max_scan_matches = max_scan_matches
        self._max_custom_steps = max_custom_steps
        self._custom_detectors: tuple[tuple[str, BoundedRegex], ...] = tuple(compiled_custom)
        self.configured_rules = tuple(rules)
        self._compile_limits = max_custom_pattern_chars, max_custom_states

    def with_configured_rules(self, rules: Sequence[tuple[str, str, str]]) -> Detector:
        combined = tuple(dict.fromkeys((*self.configured_rules, *rules)))
        if combined == self.configured_rules:
            return self
        return Detector(
            custom_patterns=combined,
            max_input_chars=self._max_input_chars,
            max_scan_matches=self._max_scan_matches,
            max_custom_pattern_chars=self._compile_limits[0],
            max_custom_states=self._compile_limits[1],
            max_custom_steps=self._max_custom_steps,
        )

    @property
    def max_custom_steps(self) -> int:
        """Maximum NFA step budget enforced per scan or shared pipeline pass."""
        return self._max_custom_steps

    @property
    def max_scan_matches(self) -> int:
        """Maximum candidate matches allowed per scan."""
        return self._max_scan_matches

    def detect_all(
        self,
        text: str,
        *,
        step_budget: StepBudget | None = None,
        match_budget_consume: Callable[[], None] | None = None,
        should_mask: Callable[[str], bool] | None = None,
    ) -> list[Detection]:
        """Detect supported identifiers in ``text`` as sorted, non-overlapping spans."""
        detections, _ = self._scan(
            text,
            step_budget=step_budget,
            match_budget_consume=match_budget_consume,
            should_mask=should_mask,
        )
        return detections

    def _scan(
        self,
        text: str,
        *,
        step_budget: StepBudget | None = None,
        match_budget_consume: Callable[[], None] | None = None,
        should_mask: Callable[[str], bool] | None = None,
        resolve: bool = True,
    ) -> tuple[list[Detection], int]:
        if type(text) is not str:
            raise PrivacyPipelineError() from None
        if len(text) > self._max_input_chars:
            raise PrivacyPipelineError() from None
        if not text:
            return [], 0

        budget = _ScanBudget(self._max_scan_matches)

        def _consume() -> None:
            budget.consume()
            if match_budget_consume is not None:
                match_budget_consume()

        detections: list[Detection] = []
        for pattern, matcher in self._PIPELINE:
            for match in pattern.finditer(text):
                _consume()
                detection = matcher(match)
                if detection is not None:
                    detections.append(detection)

        if self._custom_detectors:
            active_steps = (
                step_budget if step_budget is not None else StepBudget(self._max_custom_steps)
            )
            for entity_type, compiled in self._custom_detectors:
                for start, end in compiled.find_spans(
                    text,
                    step_budget=active_steps,
                    match_budget_consume=_consume,
                ):
                    detections.append(Detection(text[start:end], entity_type, start, end))

        if should_mask is not None:
            detections = [hit for hit in detections if should_mask(hit.entity_type)]
        return (_resolve_overlaps(detections) if resolve else detections), budget.consumed
