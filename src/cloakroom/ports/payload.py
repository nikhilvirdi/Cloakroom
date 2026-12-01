"""Lossless canonical JSON for approval snapshots."""

import json
import re
from hashlib import sha256

from cloakroom.errors import GatewayError, PolicyError
from cloakroom.ports._private import _OpaqueRecord

_MAX_DOCUMENT = 1_048_576
_MAX_DEPTH = 64
_ESCAPE = re.compile(r'["\\\x00-\x1f]')


class _Number:
    __slots__ = ("lexeme",)

    def __init__(self, lexeme: str) -> None:
        self.lexeme = lexeme


def _reject_constant(_value: str) -> None:
    raise ValueError("Non-finite JSON number.")


def _unique_members(pairs: list[tuple[str, object]]) -> dict[str, object]:
    members = dict(pairs)
    if len(members) != len(pairs):
        raise ValueError("Duplicate JSON member.")
    return members


def _escape_match(match: re.Match[str]) -> str:
    char = match[0]
    if char in ('"', "\\"):
        return "\\" + char
    return f"\\u{ord(char):04x}"


def _string(value: str) -> str:
    return '"' + _ESCAPE.sub(_escape_match, value) + '"'


def _render(value: object, depth: int) -> str:
    if depth > _MAX_DEPTH:
        raise ValueError("JSON nesting limit exceeded.")
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise ValueError("JSON members require string keys.")
        keys = sorted(value, key=lambda key: key.encode("utf-8"))
        return "{" + ",".join(f"{_string(k)}:{_render(value[k], depth + 1)}" for k in keys) + "}"
    if type(value) is list:
        return "[" + ",".join(_render(item, depth + 1) for item in value) + "]"
    if type(value) is str:
        return _string(value)
    if type(value) is _Number and re.fullmatch(
        r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value.lexeme
    ):
        return value.lexeme
    if type(value) is int:
        return str(value)
    if type(value) is bool:
        return "true" if value else "false"
    if value is None:
        return "null"
    raise ValueError("Value has no lossless JSON representation.")


def parse_lossless_json(document: bytes) -> object:
    """Parse JSON without rounding numeric values or accepting duplicate members."""
    try:
        if type(document) is bytes and len(document) <= _MAX_DOCUMENT:
            return json.loads(
                document.decode("utf-8"),
                parse_int=_Number,
                parse_float=_Number,
                parse_constant=_reject_constant,
                object_pairs_hook=_unique_members,
            )
    except (ValueError, RecursionError):
        pass
    raise PolicyError() from None


def render_lossless_json(value: object) -> bytes:
    """Encode a parsed JSON value without changing its numeric lexemes."""
    try:
        result = _render(value, 0).encode("utf-8")
        if len(result) <= _MAX_DOCUMENT:
            return result
    except (ValueError, RecursionError, RuntimeError, KeyError):
        pass
    raise PolicyError() from None


def canonical_object(document: object) -> bytes:
    """Freeze an object as canonical JSON, preserving number lexemes from wire input."""
    try:
        if type(document) is str:
            document = document.encode("utf-8")
        if type(document) is bytes:
            document = parse_lossless_json(document)
        if type(document) is dict:
            return render_lossless_json(document)
    except UnicodeError:
        pass
    raise PolicyError() from None


def is_sha256(value: object) -> bool:
    """Recognize the canonical hex representation of a SHA-256 digest."""
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


class CanonicalPayload(_OpaqueRecord):
    """Immutable canonical object bytes for private tool arguments.

    Parse fractional numbers from wire bytes with the lossless parser. A
    decoded binary float cannot recover its original JSON number spelling.
    """

    __slots__ = ("_bytes", "_sha256")

    _bytes: bytes
    _sha256: str

    def __init__(self, document: object) -> None:
        if hasattr(self, "_bytes"):
            raise PolicyError() from None
        payload = canonical_object(document)
        object.__setattr__(self, "_bytes", payload)
        object.__setattr__(self, "_sha256", sha256(payload).hexdigest())

    @property
    def sha256(self) -> str:
        return self._sha256

    def as_bytes(self) -> bytes:
        """Return the exact bytes for hashing, lossless parsing, or framing."""
        return self._bytes

    def __eq__(self, other: object) -> bool:
        return type(other) is CanonicalPayload and self._bytes == other._bytes

    def __hash__(self) -> int:
        return hash(self._bytes)


class CheckedJson(_OpaqueRecord):
    """Publishable JSON issued only after checking the candidate's exact text."""

    __slots__ = ("_json_type", "_text")

    _json_type: type[object]
    _text: str

    def __init__(self) -> None:
        raise GatewayError() from None

    @property
    def is_object(self) -> bool:
        """Whether the checked top-level value is a JSON object."""
        return self._json_type is dict

    def as_json(self) -> str:
        """Return the checked representation without a lossy decode/encode cycle."""
        return self._text
