"""Local vault operations that preserve the shared restoration contract."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import timedelta
from logging import getLogger
from threading import Lock
from time import monotonic
from typing import Any, Generic, NoReturn, TypeVar

from cloakroom._privacy.canonicalizer import CANONICAL_VERSION, Canonicalizer, _unframe
from cloakroom._privacy.encoding import _ANALYTICAL, _MAX_ENTRIES, _MAX_INVENTORY_BYTES, _frame
from cloakroom.canonical import render_lossless_json
from cloakroom.configuration.models import Entity, GazetteerAlias
from cloakroom.contracts import RestoreResult
from cloakroom.errors import UnknownHandleError, VaultError
from cloakroom.observability import Event, LogLevel, log_event
from cloakroom.ports.types import HandleMetadata, VaultRevision
from cloakroom.ports.vault import VaultAllocationPlan
from cloakroom.vault.hydrator import (
    _InvalidPlaceholder,
    _occurrences,
    _tier,
    restore_issued,
    restore_local,
)
from cloakroom.vault.storage import (
    EXACT_CANONICAL_VERSION,
    SCALAR_CANONICAL_VERSION,
    VaultStorage,
    _AllocationPlan,
    _valid_provenance,
)

_REJECTION_LIMIT = 8
_REJECTION_WINDOW = 30.0
_MAX_TRACKED_SESSIONS = 4096

_Store = TypeVar("_Store", VaultStorage, _AllocationPlan)


class _TypedMinter(Generic[_Store]):
    """Use identical comparison and restore representations for preview and storage."""

    def __init__(self, storage: _Store, *, aliases: Sequence[GazetteerAlias] = ()) -> None:
        self._storage: _Store = storage
        self._canonicalizer = Canonicalizer(aliases)
        self._aliases = tuple(alias.model_copy(deep=True) for alias in aliases)
        self._session_id: str | None = None

    @property
    def aliases(self) -> tuple[GazetteerAlias, ...]:
        """Return configured typed aliases bound to this vault canonicalizer."""
        return tuple(alias.model_copy(deep=True) for alias in self._aliases)

    def current_state(self) -> tuple[str, int]:
        """Return the active vault generation ID and committed revision."""
        return self._storage.current_revision()

    def protected_entries(
        self, *, max_entries: int = _MAX_ENTRIES, max_bytes: int = _MAX_INVENTORY_BYTES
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
        scope = self._scope(identity_scope)
        canonical, representation = self._canonicalizer.prepare(
            entity, value, measure=measure, date_format=date_format, identity_scope=scope
        )
        if self._session_id is not None:
            version = EXACT_CANONICAL_VERSION
        else:
            version = (
                CANONICAL_VERSION
                if representation.startswith(b'"') or entity in _ANALYTICAL
                else SCALAR_CANONICAL_VERSION
            )
        number = self._storage.mint_or_reuse(
            entity,
            canonical=canonical,
            restore_value=representation,
            canonical_version=version,
        )
        return f"[{entity}_{number}]"

    def _scope(self, identity_scope: str | None) -> str | None:
        if self._session_id is not None:
            if identity_scope not in (None, self._session_id):
                raise VaultError() from None
            return self._session_id
        return identity_scope

    def _mint_historical_date(
        self, value: str, canonical: bytes, *, identity_scope: str | None, generation_id: str
    ) -> str:
        """Reuse an exact authenticated DATE identity under the requested scope."""
        _, iso_date = _unframe(canonical)
        scope = (self._scope(identity_scope) or "").encode("utf-8")
        number = self._storage._mint_from_authenticated_date(
            source=canonical,
            target=_frame(scope, iso_date),
            version=EXACT_CANONICAL_VERSION if self._session_id is not None else CANONICAL_VERSION,
            restore_value=render_lossless_json(value),
            generation_id=generation_id,
        )
        return f"[DATE_{number}]"


class VaultMintPlan(_TypedMinter[_AllocationPlan]):
    """Predict exact token assignments without reserving keys, nonces or numbers."""

    def __init__(
        self,
        storage: _AllocationPlan,
        *,
        aliases: Sequence[GazetteerAlias],
        session_id: str | None,
        owner: object,
    ) -> None:
        super().__init__(storage, aliases=aliases)
        self._session_id = session_id
        self._owner = owner

    @property
    def source_state(self) -> VaultRevision:
        return self._storage.source_state

    def materialize(self) -> VaultRevision:
        if self._session_id is not None:
            raise VaultError() from None
        return self._storage.materialize()


class VaultEngine(_TypedMinter[VaultStorage]):
    """Authenticated planning, atomic minting, and session-bound issuance."""

    def __init__(
        self,
        storage: VaultStorage,
        *,
        aliases: Sequence[GazetteerAlias] = (),
        on_unknown_handles: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(storage, aliases=aliases)
        self._plan_owner = object()
        self._reject_lock = Lock()
        self._rejections: OrderedDict[str, tuple[float, int]] = OrderedDict()
        self._on_unknown_handles = on_unknown_handles

    def _check_session(self, session_id: str, *, has_handles: bool) -> None:
        if not _valid_provenance(session_id):
            raise UnknownHandleError() from None
        if has_handles:
            with self._reject_lock:
                deadline, count = self._rejections.get(session_id, (0.0, 0))
                if count >= _REJECTION_LIMIT and monotonic() < deadline:
                    raise UnknownHandleError() from None

    def _reject_handle(self, session_id: str) -> NoReturn:
        alert = False
        if _valid_provenance(session_id):
            with self._reject_lock:
                now = monotonic()
                deadline, count = self._rejections.get(session_id, (0.0, 0))
                if now >= deadline:
                    deadline, count = now + _REJECTION_WINDOW, 0
                self._rejections[session_id] = deadline, count + 1
                self._rejections.move_to_end(session_id)
                if len(self._rejections) > _MAX_TRACKED_SESSIONS:
                    self._rejections.popitem(last=False)
                alert = count + 1 == _REJECTION_LIMIT
        if alert:
            log_event(getLogger("cloakroom"), LogLevel.WARNING, Event.UNKNOWN_HANDLE_RATE_LIMIT)
            if self._on_unknown_handles is not None:
                with suppress(Exception):
                    self._on_unknown_handles()
        raise UnknownHandleError() from None

    def validate_session_handles(self, session_id: str, tokens: list[str]) -> list[HandleMetadata]:
        self._check_session(session_id, has_handles=bool(tokens))
        if type(tokens) is not list or len(tokens) > 4096:
            self._reject_handle(session_id)
        identities: list[tuple[Entity, int]] = []
        try:
            for token in tokens:
                if type(token) is not str or len(token) > 64:
                    raise _InvalidPlaceholder
                matches = tuple(_occurrences(token))
                if len(matches) != 1 or matches[0].token != token:
                    raise _InvalidPlaceholder
                identities.append(matches[0].identity)
        except _InvalidPlaceholder:
            self._reject_handle(session_id)
        result = self._storage._session_metadata(session_id, identities)
        if None in result:
            self._reject_handle(session_id)
        return [item for item in result if item is not None]

    def preview_mints(
        self, session_id: str | None = None, *, max_entries: int, max_bytes: int
    ) -> VaultMintPlan:
        if session_id is not None and not _valid_provenance(session_id):
            raise VaultError() from None
        return VaultMintPlan(
            self._storage.preview_mints(max_entries=max_entries, max_bytes=max_bytes),
            aliases=self.aliases,
            session_id=session_id,
            owner=self._plan_owner,
        )

    def materialize(
        self, plan: VaultAllocationPlan, issued_handles: tuple[HandleMetadata, ...]
    ) -> VaultRevision:
        if (
            type(plan) is not VaultMintPlan
            or plan._owner is not self._plan_owner
            or type(issued_handles) is not tuple
        ):
            raise VaultError() from None
        return plan._storage.materialize(session_id=plan._session_id, metadata=issued_handles)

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
        """Local compatibility API. Host requests use the session-bound Hydrator."""
        return restore_local(
            self._storage,
            arguments,
            validate_arguments=validate_arguments,
            is_path_permitted=is_path_permitted,
        )

    def reveal_issued(self, session_id: str, token: str) -> str | None:
        """Operator-only: one handle issued to ``session_id`` as its real value, or ``None``."""
        return restore_issued(self._storage, session_id, token)

    def is_current_generation(self, generation_id: str) -> bool:
        return self._storage.is_current_generation(generation_id)

    def rotate(self) -> None:
        self._storage.rotate()

    def rotate_keys(self) -> None:
        self._storage.rotate_keys()

    def export_backup(self, passphrase: str) -> bytes:
        return self._storage.export_backup(passphrase)

    def purge_older_than(self, duration: timedelta) -> int:
        return self._storage.purge_older_than(duration)

    def wipe(self) -> None:
        self._storage.wipe()
