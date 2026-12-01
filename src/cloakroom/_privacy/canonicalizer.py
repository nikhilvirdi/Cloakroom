"""Typed vault comparison identities and exact JSON restore representations."""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation

from cloakroom._privacy.encoding import _ANALYTICAL, _ENTITIES, _frame
from cloakroom._privacy.identity import normalize_entity
from cloakroom._privacy.presentation import measurement_projection
from cloakroom.canonical import _Number, parse_lossless_json, render_lossless_json
from cloakroom.configuration.models import Entity, GazetteerAlias, alias_bindings
from cloakroom.errors import PolicyError, VaultError

CANONICAL_VERSION = 2
_DECIMAL = r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
_NUMBER = re.compile(_DECIMAL, re.ASCII)
_MEASURE_PREFIX = re.compile(rf"(\S(?:.*\S)?)\s+({_DECIMAL})")
_MEASURE_SUFFIX = re.compile(rf"({_DECIMAL})\s+(\S(?:.*\S)?)")
_DATE_DIRECTIVE = re.compile(r"%[A-Za-z%]")


def _unframe(value: bytes) -> tuple[bytes, bytes]:
    first_length = int.from_bytes(value[:4], "big")
    offset = 4 + first_length
    if offset + 4 > len(value):
        raise VaultError() from None
    second_length = int.from_bytes(value[offset : offset + 4], "big")
    if offset + 4 + second_length != len(value):
        raise VaultError() from None
    return value[4:offset], value[offset + 4 :]


def _decimal_key(value: str) -> bytes:
    if len(value) > 128 or _NUMBER.fullmatch(value) is None:
        raise VaultError() from None
    number = Decimal(value)
    sign, digits, exponent = number.as_tuple()
    if not isinstance(exponent, int) or abs(exponent) > 10_000:
        raise VaultError() from None
    coefficient = "".join(map(str, digits))
    if not coefficient.strip("0"):
        return b"0"
    significant = coefficient.rstrip("0")
    exponent += len(coefficient) - len(significant)
    return f"{sign}:{significant}:{exponent}".encode("ascii")


def _date_key(value: str, date_format: str | None) -> bytes:
    format_string = "%Y-%m-%d" if date_format is None else date_format
    directives = _DATE_DIRECTIVE.findall(format_string)
    separators = _DATE_DIRECTIVE.sub("", format_string)
    if (
        len(format_string) > 64
        or sorted(directives) != ["%Y", "%d", "%m"]
        or re.fullmatch(r"[-./ ]*", separators) is None
    ):
        raise VaultError() from None
    fields = {"%Y": r"(?P<year>[0-9]{4})", "%m": r"(?P<month>[0-9]{2})", "%d": r"(?P<day>[0-9]{2})"}
    parts = re.split(r"(%[Ymd])", format_string)
    match = re.fullmatch("".join(fields.get(part, re.escape(part)) for part in parts), value)
    if match is None:
        raise VaultError() from None
    parsed = date(int(match["year"]), int(match["month"]), int(match["day"]))
    return parsed.isoformat().encode("ascii")


class Canonicalizer:
    """Interpret aliases from trusted, typed configuration before hashing any identity."""

    def __init__(self, aliases: Sequence[GazetteerAlias] = ()) -> None:
        try:
            self._aliases = alias_bindings(aliases)
            return
        except ValueError:
            pass
        raise VaultError() from None

    def _alias(self, entity: Entity, value: str) -> str:
        normalized = normalize_entity(entity, value)
        return self._aliases.get((entity, normalized), normalized)

    def _measure(self, entity: Entity, value: str) -> str:
        if not value and entity == "QUANTITY":
            return ""
        normalized = self._alias(entity, value)
        if entity == "AMOUNT":
            if re.fullmatch(r"[a-z]{3}", normalized) is None:
                raise VaultError() from None
            return normalized.upper()
        if not normalized or _NUMBER.fullmatch(normalized) is not None:
            raise VaultError() from None
        return normalized

    def _analytical(
        self, entity: Entity, value: str, measure: str | None, date_format: str | None
    ) -> bytes:
        if entity == "DATE":
            if measure is not None:
                raise VaultError() from None
            normalized = normalize_entity(entity, value)
            compared = self._aliases.get((entity, normalized), normalized)
            alias_changed_format = compared != normalized and re.fullmatch(
                r"[0-9]{4}-[0-9]{2}-[0-9]{2}", compared
            )
            formatted = compared if compared != normalized else value
            return _date_key(formatted, None if alias_changed_format else date_format)
        if date_format is not None:
            raise VaultError() from None

        visible: str | None = None
        lexeme = measurement_projection(value).text.strip()
        if _NUMBER.fullmatch(lexeme) is None:
            prefix = _MEASURE_PREFIX.fullmatch(lexeme)
            suffix = _MEASURE_SUFFIX.fullmatch(lexeme)
            if prefix is not None and suffix is None:
                visible, lexeme = prefix.groups()
            elif suffix is not None and prefix is None:
                lexeme, visible = suffix.groups()
            else:
                raise VaultError() from None
        context = self._measure(entity, measure) if measure is not None else None
        if visible is not None:
            explicit = self._measure(entity, visible)
            if context is not None and explicit != context:
                raise VaultError() from None
            context = explicit
        if context is None:
            raise VaultError() from None
        return _frame(context.encode("utf-8"), _decimal_key(lexeme))

    def prepare(
        self,
        entity: Entity,
        value: str | int | bytes,
        *,
        measure: str | None = None,
        date_format: str | None = None,
        identity_scope: str | None = None,
    ) -> tuple[bytes, bytes]:
        """Return private comparison and restore bytes for one original JSON scalar."""
        try:
            if entity not in _ENTITIES:
                raise VaultError() from None
            scalar = parse_lossless_json(value) if type(value) is bytes else value
            original = render_lossless_json(scalar)
            if entity in _ANALYTICAL:
                if entity == "DATE" and type(scalar) is not str:
                    raise VaultError() from None
                if type(scalar) is str:
                    text = scalar
                elif type(scalar) is _Number:
                    text = scalar.lexeme
                elif type(scalar) is int:
                    text = str(scalar)
                else:
                    raise VaultError() from None
                canonical = self._analytical(entity, text, measure, date_format)
            else:
                if measure is not None or date_format is not None:
                    raise VaultError() from None
                if type(scalar) is str:
                    canonical = self._alias(entity, scalar).encode("utf-8")
                elif type(scalar) in (_Number, int, bool):
                    # A separately versioned scalar identity cannot alias a JSON string.
                    canonical = original
                else:
                    raise VaultError() from None
            if not canonical or (identity_scope is not None and not identity_scope):
                raise VaultError() from None
            scope = b"" if identity_scope is None else identity_scope.encode("utf-8")
            return _frame(scope, canonical), original
        except (InvalidOperation, PolicyError, ValueError, TypeError):
            pass
        raise VaultError() from None
