"""Built-in identifier detectors and checksum validators.

Provides deterministic, linear-time detection for structured identifiers
(Aadhaar, payment cards, PAN, IFSC, email, phone, and known secret formats)
independent of vault storage, configuration loading, and pipeline orchestration.
Custom regex execution is intentionally deferred until bounded execution is
implemented.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import Final, NamedTuple

from cloakroom.errors import PrivacyPipelineError

_DEFAULT_MAX_INPUT_CHARS: Final[int] = 1_048_576
_DEFAULT_MAX_SCAN_MATCHES: Final[int] = 10_000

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

_ENTITY_PRIORITY: Final[dict[str, int]] = {
    "SECRET": 5,
    "EMAIL": 4,
    "GOVID": 3,
    "ACCT": 2,
    "PHONE": 1,
}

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
    """Select non-overlapping detections in O(M log M), failing closed on partial overlaps.

    Contained spans (or equal spans of lower entity priority) are subsumed by the enclosing span
    so no portion of a detected span is exposed and exact span restoration stays intact. True
    crossing overlaps cannot drop, merge, or split spans safely and raise ``PrivacyPipelineError``.
    """
    if not detections:
        return []

    ordered = sorted(
        detections,
        key=lambda d: (d.start, -(d.end - d.start), -_ENTITY_PRIORITY.get(d.entity_type, 0)),
    )
    selected: list[Detection] = []
    for candidate in ordered:
        if not selected:
            selected.append(candidate)
            continue

        previous = selected[-1]
        if candidate.start >= previous.end:
            selected.append(candidate)
        elif candidate.end <= previous.end:
            continue
        else:
            raise PrivacyPipelineError() from None

    return selected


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
    ) -> None:
        """Initialize the built-in detector.

        Custom regex execution is deferred until a bounded execution runtime is
        available; passing non-empty custom patterns fails closed.
        """
        if custom_patterns is not None:
            if not isinstance(custom_patterns, Sequence) or isinstance(
                custom_patterns, (str, bytes)
            ):
                raise PrivacyPipelineError() from None
            if len(custom_patterns) > 0:
                raise PrivacyPipelineError() from None
        if type(max_input_chars) is not int or max_input_chars < 1:
            raise PrivacyPipelineError() from None
        if type(max_scan_matches) is not int or max_scan_matches < 1:
            raise PrivacyPipelineError() from None

        self._max_input_chars = max_input_chars
        self._max_scan_matches = max_scan_matches

    def detect_all(self, text: str) -> list[Detection]:
        """Detect supported identifiers in ``text`` as sorted, non-overlapping spans."""
        detections, _ = self._scan(text)
        return detections

    def _scan(self, text: str) -> tuple[list[Detection], int]:
        if type(text) is not str:
            raise PrivacyPipelineError() from None
        if len(text) > self._max_input_chars:
            raise PrivacyPipelineError() from None
        if not text:
            return [], 0

        budget = _ScanBudget(self._max_scan_matches)
        detections: list[Detection] = []
        for pattern, matcher in self._PIPELINE:
            for match in pattern.finditer(text):
                budget.consume()
                detection = matcher(match)
                if detection is not None:
                    detections.append(detection)
        return _resolve_overlaps(detections), budget.consumed
