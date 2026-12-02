"""Authenticated argument decryption and purpose-specific local projections."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from contextlib import suppress
from dataclasses import dataclass
from hmac import compare_digest
from typing import TYPE_CHECKING, cast
from unicodedata import category

from cloakroom._privacy.encoding import (
    _ANALYTICAL,
    _ENTITIES,
    _HANDLE_START,
    _HANDLE_TOKEN,
    _MAX_NUMBER,
    _MAX_VALUE_BYTES,
)
from cloakroom.canonical import _Number, canonical_object, parse_lossless_json, render_lossless_json
from cloakroom.contracts import (
    BlockedRestore,
    CloakedEntity,
    RestoreBlockReason,
    Restored,
    RestoreResult,
)
from cloakroom.errors import GatewayError, PolicyError, SnapshotError, VaultError
from cloakroom.ports.execution import (
    ApprovalChallenge,
    DispatchAuthorization,
    PreparedCall,
    SnapshotAuthorization,
    SnapshotTarget,
    ToolRequest,
)
from cloakroom.ports.payload import CanonicalPayload
from cloakroom.ports.types import Entity, HydratedPreview, PolicyAction, ToolBinding, VaultRevision
from cloakroom.ports.vault import HydrationAuthority
from cloakroom.vault.storage import VaultStorage, _validate_restore_representation

if TYPE_CHECKING:
    from cloakroom.vault.engine import VaultEngine

_IDENTIFIER_TYPES = frozenset({"EMAIL", "PHONE", "ACCT", "GOVID", "MED_ID", "SECRET"})
_MAX_OCCURRENCES = 4096
_MAX_TOKENS = 1024
_SELECTOR = re.compile(
    r"\.([A-Za-z_][A-Za-z_0-9-]*)|\[([0-9]{1,9})\]|\[(['\"])([A-Za-z_][A-Za-z_0-9-]*)\3\]"
)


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
    for match in _HANDLE_START.finditer(text):
        token = _HANDLE_TOKEN.match(text, match.start())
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


def restore_local(
    storage: VaultStorage,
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
        with storage._restore_snapshot(tokens) as (state, snapshot):
            values = snapshot
            generation = state[0]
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
    if not storage.is_current_generation(generation):
        return BlockedRestore(RestoreBlockReason.VAULT_UNAVAILABLE)
    return restored


def restore_issued(storage: VaultStorage, session_id: str, token: str) -> str | None:
    """The value behind one handle that was issued to ``session_id``, for the operator's own view.

    This is the same session-scoped read the hydrator uses for review and dispatch, so a handle the
    session was never issued, a stale one, and a ``SECRET`` all give ``None``. Exact-canonical values
    are included, which the unscoped ``restore_local`` deliberately never returns.
    """
    strings: dict[str, tuple[_Occurrence, ...]] = {}
    tokens: dict[tuple[Entity, int], str] = {}
    try:
        parsed = parse_lossless_json(canonical_object({"v": token}))
        if _collect(parsed, strings, tokens) != 1 or any(e == "SECRET" for e, _ in tokens):
            return None
        (only,) = strings[token]
        if (only.start, only.end) != (0, len(token)):
            return None  # one whole handle, not text that happens to contain one
        with storage._restore_snapshot(tokens, session_id=session_id) as (_, values):
            if values is None:
                return None
            restored = _Restoration(values, strings).replace(parsed)
    except (GatewayError, PolicyError, VaultError, _InvalidPlaceholder):
        return None
    value = cast(dict[str, object], restored)["v"]
    if type(value) is str:
        return value
    return render_lossless_json(value).decode("ascii")  # a number or flag, as written


def _select_locator(payload: CanonicalPayload, selector: str) -> str:
    if not selector.startswith("$") or len(selector) > 1024:
        raise SnapshotError() from None
    value = parse_lossless_json(payload.as_bytes())
    offset = 1
    while offset < len(selector):
        step = _SELECTOR.match(selector, offset)
        if step is None:
            raise SnapshotError() from None
        field, index, _, bracketed = step.groups()
        if index is not None and type(value) is list and int(index) < len(value):
            value = value[int(index)]
        elif index is None and type(value) is dict and (field or bracketed) in value:
            value = value[field or bracketed]
        else:
            raise SnapshotError() from None
        offset = step.end()
    if type(value) is not str or not value.strip() or "\x00" in value:
        raise SnapshotError() from None
    return value


def _review_text(payload: CanonicalPayload) -> str:
    def escape(char: str) -> str:
        if char in "<>&" or category(char) in {"Cc", "Cf", "Zl", "Zp"}:
            return f"\\u{ord(char):04x}" if ord(char) <= 0xFFFF else f"\\U{ord(char):08x}"
        return char

    return "".join(map(escape, payload.as_bytes().decode("utf-8")))


class Hydrator:
    """Project the same authenticated payload for review, snapshot, and dispatch."""

    def __init__(self, vault: VaultEngine, authority: HydrationAuthority) -> None:
        self._vault = vault
        self._authority = authority

    def _hydrate(
        self,
        request: ToolRequest,
        expected: VaultRevision | None = None,
    ) -> tuple[VaultRevision, CanonicalPayload]:
        session_id = request.session_id
        strings: dict[str, tuple[_Occurrence, ...]] = {}
        tokens: dict[tuple[Entity, int], str] = {}
        try:
            parsed = parse_lossless_json(request.cloaked_args.as_bytes())
            if _collect(parsed, strings, tokens) > _MAX_OCCURRENCES:
                raise _InvalidPlaceholder
        except (PolicyError, _InvalidPlaceholder):
            self._vault._reject_handle(session_id)
        self._vault._check_session(session_id, has_handles=bool(tokens))
        hydrated: CanonicalPayload | None = None
        with self._vault._storage._restore_snapshot(
            tokens,
            session_id=session_id,
            expected=expected,
        ) as (
            state,
            values,
        ):
            if values is not None:
                with suppress(GatewayError, PolicyError, _InvalidPlaceholder):
                    hydrated = CanonicalPayload(_Restoration(values, strings).replace(parsed))
        if expected is not None and state != expected:
            raise VaultError() from None
        if values is None:
            self._vault._reject_handle(session_id)
        if hydrated is None:
            raise VaultError() from None
        return state, hydrated

    def _verified(self, call: PreparedCall) -> CanonicalPayload:
        _, payload = self._hydrate(call.request, call.vault_revision)
        if not compare_digest(payload.sha256, call.hydrated_payload_hash):
            raise VaultError() from None
        return payload

    def prepare(
        self,
        request: ToolRequest,
        *,
        entry_id: str,
        policy_action: PolicyAction,
    ) -> PreparedCall:
        if type(request) is not ToolRequest:
            raise VaultError() from None
        state, payload = self._hydrate(request)
        return PreparedCall(entry_id, request, state, payload.sha256, policy_action)

    def preview(self, challenge: ApprovalChallenge) -> HydratedPreview:
        self._authority.verify_preview(challenge)
        payload = self._verified(challenge.call)
        self._authority.verify_preview(challenge)
        return HydratedPreview(payload.sha256, _review_text(payload))

    def resolve_snapshot_target(
        self,
        authorization: SnapshotAuthorization,
        binding: ToolBinding,
    ) -> SnapshotTarget:
        self._authority.verify_snapshot(authorization)
        request = authorization.call.request
        if (
            type(binding) is not ToolBinding
            or binding.server_id != request.server_id
            or binding.tool_name != request.tool_name
            or binding.r_class is not request.reversibility_class
            or binding.sink_class is not request.sink_class
            or not compare_digest(binding.pin_sha256, request.binding_hash)
            or binding.snapshot_kind not in ("fs", "sqlite")
            or binding.snapshot_target is None
        ):
            raise SnapshotError() from None
        payload = self._verified(authorization.call)
        locator = _select_locator(payload, binding.snapshot_target)
        self._authority.verify_snapshot(authorization)
        return SnapshotTarget(authorization, binding.snapshot_kind, locator)

    def hydrate_verified(self, authorization: DispatchAuthorization) -> CanonicalPayload:
        self._authority.verify_dispatch(authorization)
        payload = self._verified(authorization.request.call)
        self._authority.verify_dispatch(authorization)
        return payload
