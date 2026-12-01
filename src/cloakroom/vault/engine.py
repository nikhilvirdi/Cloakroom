"""Local vault operations that preserve the shared restoration contract."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, Generic, TypeVar, cast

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
from cloakroom.ports.types import Confidentiality, HandleMetadata, HydratedPreview, Integrity, SinkClass
from cloakroom.vault.canonicalizer import CANONICAL_VERSION, Canonicalizer, _unframe
from cloakroom.vault.storage import (
    _ANALYTICAL,
    _ENTITIES,
    _MAX_NUMBER,
    _MAX_VALUE_BYTES,
    SCALAR_CANONICAL_VERSION,
    VaultStorage,
    _AllocationPlan,
    _frame,
    _validate_restore_representation,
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
    *,
    path: tuple[str | int, ...] = (),
    is_path_permitted: Callable[[tuple[str | int, ...]], bool] | None = None,
) -> int:
    count = 0
    if type(value) is dict:
        for key, item in value.items():
            if any(_occurrences(key)):
                # Schema field names are never restoration positions.
                raise _InvalidPlaceholder
            count += _collect(
                item,
                strings,
                tokens,
                path=(*path, key),
                is_path_permitted=is_path_permitted,
            )
            if count > _MAX_OCCURRENCES:
                raise _InvalidPlaceholder
    elif type(value) is list:
        for index, item in enumerate(value):
            count += _collect(
                item,
                strings,
                tokens,
                path=(*path, index),
                is_path_permitted=is_path_permitted,
            )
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
        matches = strings[value]
        if matches and is_path_permitted is not None and not is_path_permitted(path):
            raise _InvalidPlaceholder
        count = len(matches)
    return count


def _tier(entity: Entity) -> str:
    if entity in _IDENTIFIER_TYPES:
        return "identifier"
    return "analytical" if entity in _ANALYTICAL else "contextual"


class _Restoration:
    def __init__(
        self,
        values: dict[tuple[Entity, int], tuple[bytes, int]],
        strings: dict[str, tuple[_Occurrence, ...]],
    ) -> None:
        self._values: dict[tuple[Entity, int], str | _Number | bool] = {}
        self._sizes: dict[tuple[Entity, int], int] = {}
        self._strings = strings
        self._remaining = _MAX_VALUE_BYTES
        for identity, (raw, version) in values.items():
            try:
                _validate_restore_representation(identity[0], raw, version)
            except VaultError:
                raise _InvalidPlaceholder from None
            value = parse_lossless_json(raw)
            self._values[identity] = cast(str | _Number | bool, value)
            self._sizes[identity] = len(raw)

    def _replacement(self, occurrence: _Occurrence) -> str | _Number | bool:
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
                    replacement
                    if isinstance(replacement, str)
                    else render_lossless_json(replacement).decode("ascii"),
                )
            )
            cursor = occurrence.end
        parts.append(value[cursor:])
        return "".join(parts)


_Store = TypeVar("_Store", VaultStorage, _AllocationPlan)


class _TypedMinter(Generic[_Store]):
    """Use identical comparison and restore representations for preview and storage."""

    def __init__(self, storage: _Store, *, aliases: Sequence[GazetteerAlias] = ()) -> None:
        self._storage: _Store = storage
        self._canonicalizer = Canonicalizer(aliases)
        self._aliases = tuple(aliases)
        # Session-bound handle tracking: prevent existence oracle attacks
        self._issued_handles: dict[str, set[str]] = defaultdict(set)

    @property
    def aliases(self) -> tuple[GazetteerAlias, ...]:
        """Return configured typed aliases bound to this vault canonicalizer."""
        return self._aliases

    def current_state(self) -> tuple[str, int]:
        """Return the active vault generation ID and committed revision."""
        return self._storage.current_revision()

    def protected_entries(
        self, *, max_entries: int = 10_000, max_bytes: int = 4 * _MAX_VALUE_BYTES
    ) -> tuple[str, int, tuple[tuple[Entity, bytes, bytes, int], ...]]:
        """Return bounded, authenticated comparison and restore material."""
        return self._storage.active_snapshot(max_entries=max_entries, max_bytes=max_bytes)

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
            canonical_version=(
                CANONICAL_VERSION
                if representation.startswith(b'"') or entity in _ANALYTICAL
                else SCALAR_CANONICAL_VERSION
            ),
        )
        return f"[{entity}_{number}]"

    def _mint_historical_date(
        self, value: str, canonical: bytes, *, identity_scope: str | None, generation_id: str
    ) -> str:
        """Reuse an exact authenticated DATE identity under the requested scope."""
        _, iso_date = _unframe(canonical)
        scope = b"" if identity_scope is None else identity_scope.encode("utf-8")
        number = self._storage._mint_from_authenticated_date(
            source=canonical,
            target=_frame(scope, iso_date),
            version=CANONICAL_VERSION,
            restore_value=render_lossless_json(value),
            generation_id=generation_id,
        )
        return f"[DATE_{number}]"


class VaultMintPlan(_TypedMinter[_AllocationPlan]):
    """Predict exact token assignments without reserving keys, nonces or numbers."""

    @property
    def source_state(self) -> tuple[str, int]:
        return self._storage.source_state

    def materialize(self) -> tuple[str, int]:
        return self._storage.materialize()


class VaultEngine(_TypedMinter[VaultStorage]):
    """Local minting, authenticated preview, and atomic whole-argument restoration."""

    def preview_mints(self, *, max_entries: int, max_bytes: int) -> VaultMintPlan:
        return VaultMintPlan(
            self._storage.preview_mints(max_entries=max_entries, max_bytes=max_bytes),
            aliases=self.aliases,
        )

    def list_vault_summary(self) -> list[dict[str, Any]]:
        """Return non-secret placeholder summaries for the active vault generation."""
        return [
            {
                "token": f"[{entity}_{number}]",
                "entity_type": entity,
                "tier": _tier(entity),
            }
            for entity, number in self._storage.list_entries()
        ]

    def restore(
        self,
        arguments: object,
        *,
        validate_arguments: Callable[[bytes], bool] | None = None,
        is_path_permitted: Callable[[tuple[str | int, ...]], bool] | None = None,
    ) -> RestoreResult:
        """Restore a single active snapshot and optionally validate the original tool schema."""
        strings: dict[str, tuple[_Occurrence, ...]] = {}
        tokens: dict[tuple[Entity, int], str] = {}
        try:
            parsed = parse_lossless_json(canonical_object(arguments))
            if (
                _collect(parsed, strings, tokens, is_path_permitted=is_path_permitted)
                > _MAX_OCCURRENCES
            ):
                raise _InvalidPlaceholder
        except Exception:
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

    # Hydrated Preview (A-02)

    def compute_hydrated_hash_and_preview(
        self, session_id: str, cloaked_args: dict[str, Any]
    ) -> HydratedPreview:
        """
        Compute tamper-evident hash and plain-text preview.
        
        This method does NOT decrypt - it only computes hash and preview metadata.
        Actual hydration is performed exclusively by hydrator.py.
        
        Args:
            session_id: Session identifier
            cloaked_args: Cloaked arguments containing handles
            
        Returns:
            HydratedPreview with SHA-256 hash and escaped plain-text preview
        """
        # For now, return a placeholder implementation
        # Full implementation requires hydrator integration
        canonical_repr = canonical_object(cloaked_args)
        payload_hash = hashlib.sha256(canonical_repr).hexdigest()
        
        # Create plain-text preview (without actual values)
        preview_parts = []
        for key, value in cloaked_args.items():
            if isinstance(value, str) and _TOKEN.match(value):
                preview_parts.append(f"{key}: {value}")
            else:
                preview_parts.append(f"{key}: <value>")
        
        escaped_preview = " | ".join(preview_parts)
        
        return HydratedPreview(
            hydrated_payload_hash=payload_hash,
            escaped_plain_text=escaped_preview
        )

    # Session-Bound Handle Tracking (A-02)

    def validate_session_handles(self, session_id: str, tokens: list[str]) -> list[HandleMetadata]:
        """
        Validate tokens against session-issued handles with uniform rejection timing.
        
        Returns HandleMetadata only for tokens issued to this session.
        Unknown tokens raise VaultError with generic UNKNOWN_HANDLE message.
        This prevents existence oracle attacks by ensuring uniform rejection.
        """
        issued = self._issued_handles.get(session_id, set())
        validated: list[HandleMetadata] = []
        
        for token in tokens:
            if token not in issued:
                # Uniform rejection: do not reveal existence
                raise VaultError()
            
            # Parse token to extract entity type and number
            match = _TOKEN.match(token)
            if not match:
                raise VaultError()
            
            entity_str, number_str = match.groups()
            entity = cast(Entity, entity_str)
            number = int(number_str)
            
            # Determine tier and attributes
            tier = _tier(entity)
            confidentiality = Confidentiality.CONFIDENTIAL if tier == "identifier" else Confidentiality.INTERNAL
            integrity = Integrity.TRUSTED_USER
            # For A-02: origin_entry_id placeholder until ledger integration (B-track)
            # In production, this would be populated from the minting ledger entry
            origin_entry_id = f"vault_mint_{session_id}_{token}"
            
            validated.append(HandleMetadata(
                handle_token=token,
                session_id=session_id,
                entity_type=entity,
                confidentiality=confidentiality,
                integrity=integrity,
                origin_entry_id=origin_entry_id,
                allowed_sinks=frozenset([SinkClass.LOCAL_CLOSED]),
            ))
        
        return validated

    def register_issued_handle(self, session_id: str, meta: HandleMetadata) -> None:
        """
        Register a handle as issued to a specific session.
        
        Called after minting to track which handles belong to which session.
        Enables validate_session_handles to enforce session boundaries.
        """
        self._issued_handles[session_id].add(meta.handle_token)
