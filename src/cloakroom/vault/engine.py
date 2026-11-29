"""Local vault operations that preserve the shared restoration contract."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import cast

from cloakroom.canonical import _Number, canonical_object, parse_lossless_json, render_lossless_json
from cloakroom.configuration.models import Entity, GazetteerAlias
from cloakroom.contracts import (
    BlockedRestore,
    CloakedEntity,
    RestoreBlockReason,
    Restored,
    RestoreResult,
)
from cloakroom.errors import GatewayError, PolicyError, VaultError
from cloakroom.vault.canonicalizer import CANONICAL_VERSION, Canonicalizer
from cloakroom.vault.storage import (
    _ANALYTICAL,
    _ENTITIES,
    _MAX_NUMBER,
    _MAX_VALUE_BYTES,
    VaultStorage,
)

_IDENTIFIER_TYPES = frozenset({"EMAIL", "PHONE", "ACCT", "GOVID", "MED_ID", "SECRET"})
_KNOWN = "|".join(r"MED[-_]ID" if entity == "MED_ID" else entity for entity in sorted(_ENTITIES))
_START = re.compile(
    rf"\[(?:\s*_*\s*(?i:{_KNOWN})(?=[_\s\]]|[+-]?\d|$)|\s*_*\s*[^\W\d_][\w-]*_(?=[\s+-]*\d))"
)
_TOKEN = re.compile(r"\[([A-Z][A-Z_]+)_([1-9][0-9]{0,18})\]")
_MAX_OCCURRENCES = 4_096
_MAX_TOKENS = 1_024


class _InvalidPlaceholder(Exception):
    pass


@dataclass(frozen=True)
class _Occurrence:
    start: int
    end: int
    entity: Entity
    number: int

    @property
    def identity(self) -> tuple[Entity, int]:
        return self.entity, self.number

    @property
    def token(self) -> str:
        return f"[{self.entity}_{self.number}]"


def _occurrences(text: str) -> Iterator[_Occurrence]:
    for match in _START.finditer(text):
        token = _TOKEN.match(text, match.start())
        if token is None:
            raise _InvalidPlaceholder
        entity, digits = token.groups()
        number = int(digits)
        if entity not in _ENTITIES or number > _MAX_NUMBER:
            raise _InvalidPlaceholder
        yield _Occurrence(token.start(), token.end(), cast(Entity, entity), number)


def _collect(
    value: object,
    strings: dict[str, tuple[_Occurrence, ...]],
    tokens: dict[tuple[Entity, int], str],
) -> int:
    count = 0
    if type(value) is dict:
        for key, item in value.items():
            if any(_occurrences(key)):
                # Schema field names are never restoration positions.
                raise _InvalidPlaceholder
            count += _collect(item, strings, tokens)
            if count > _MAX_OCCURRENCES:
                raise _InvalidPlaceholder
    elif type(value) is list:
        for item in value:
            count += _collect(item, strings, tokens)
            if count > _MAX_OCCURRENCES:
                raise _InvalidPlaceholder
    elif type(value) is str:
        if value not in strings:
            matches = tuple(_occurrences(value))
            strings[value] = matches
            for occurrence in matches:
                tokens[occurrence.identity] = occurrence.token
                if len(tokens) > _MAX_TOKENS:
                    raise _InvalidPlaceholder
        count = len(strings[value])
    return count


def _tier(entity: Entity) -> str:
    if entity in _IDENTIFIER_TYPES:
        return "identifier"
    return "analytical" if entity in _ANALYTICAL else "contextual"


class _Restoration:
    def __init__(
        self,
        values: dict[tuple[Entity, int], bytes],
        strings: dict[str, tuple[_Occurrence, ...]],
    ) -> None:
        self._values: dict[tuple[Entity, int], str | _Number] = {}
        self._sizes: dict[tuple[Entity, int], int] = {}
        self._strings = strings
        self._remaining = _MAX_VALUE_BYTES
        for identity, raw in values.items():
            value = parse_lossless_json(raw)
            if type(value) is not str and (
                type(value) is not _Number
                or identity[0] not in _ANALYTICAL
                or identity[0] == "DATE"
            ):
                raise _InvalidPlaceholder
            self._values[identity] = value
            self._sizes[identity] = len(raw)

    def _replacement(self, occurrence: _Occurrence) -> str | _Number:
        self._remaining -= self._sizes[occurrence.identity]
        if self._remaining < 0:
            raise _InvalidPlaceholder
        return self._values[occurrence.identity]

    def replace(self, value: object) -> object:
        if type(value) is dict:
            return {key: self.replace(item) for key, item in value.items()}
        if type(value) is list:
            return [self.replace(item) for item in value]
        if type(value) is not str:
            return value
        occurrences = self._strings[value]
        if not occurrences:
            return value
        if len(occurrences) == 1 and occurrences[0].start == 0 and occurrences[0].end == len(value):
            return self._replacement(occurrences[0])
        parts: list[str] = []
        cursor = 0
        for occurrence in occurrences:
            replacement = self._replacement(occurrence)
            parts.extend(
                (
                    value[cursor : occurrence.start],
                    replacement if isinstance(replacement, str) else replacement.lexeme,
                )
            )
            cursor = occurrence.end
        parts.append(value[cursor:])
        return "".join(parts)


class VaultEngine:
    """Typed canonicalization, local minting, and atomic whole-argument restoration."""

    def __init__(self, storage: VaultStorage, *, aliases: Sequence[GazetteerAlias] = ()) -> None:
        self._storage = storage
        self._canonicalizer = Canonicalizer(aliases)

    def mint_or_reuse(
        self,
        entity: Entity,
        value: str | int | bytes,
        *,
        measure: str | None = None,
        date_format: str | None = None,
        identity_scope: str | None = None,
    ) -> str:
        canonical, representation = self._canonicalizer.prepare(
            entity, value, measure=measure, date_format=date_format, identity_scope=identity_scope
        )
        number = self._storage.mint_or_reuse(
            entity,
            canonical=canonical,
            restore_value=representation,
            canonical_version=CANONICAL_VERSION,
        )
        return f"[{entity}_{number}]"

    def restore(
        self,
        arguments: object,
        *,
        validate_arguments: Callable[[bytes], bool] | None = None,
    ) -> RestoreResult:
        """Restore a single active snapshot and optionally validate the original tool schema."""
        strings: dict[str, tuple[_Occurrence, ...]] = {}
        tokens: dict[tuple[Entity, int], str] = {}
        try:
            parsed = parse_lossless_json(canonical_object(arguments))
            if _collect(parsed, strings, tokens) > _MAX_OCCURRENCES:
                raise _InvalidPlaceholder
        except (PolicyError, _InvalidPlaceholder):
            return BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)

        used = tuple(
            CloakedEntity(token, entity, _tier(entity), "vault_restore")
            for (entity, _), token in tokens.items()
        )
        try:
            with self._storage._restore_snapshot(tokens) as (generation, snapshot):
                values = snapshot
        except VaultError:
            return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)

        if values is None:
            return BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)
        try:
            restoration = _Restoration(values, strings)
            restored = Restored(
                render_lossless_json(restoration.replace(parsed)),
                used,
                any(entry.tier == "identifier" for entry in used),
                vault_generation_id=generation,
            )
        except (GatewayError, PolicyError, _InvalidPlaceholder):
            return BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)

        if validate_arguments is not None:
            try:
                if validate_arguments(restored.restored_arguments) is not True:
                    return BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)
            except Exception:
                return BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)
        if not self._storage.is_current_generation(generation):
            return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)
        return restored

    def is_current_generation(self, generation_id: str) -> bool:
        return self._storage.is_current_generation(generation_id)

    def rotate(self) -> None:
        self._storage.rotate()

    def wipe(self) -> None:
        self._storage.wipe()
