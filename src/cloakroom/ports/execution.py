"""Shared request, approval, and dispatch records for the execution pipeline."""

from __future__ import annotations

from _thread import LockType
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from hmac import compare_digest
from threading import Lock
from typing import Literal

from cloakroom.errors import DispatcherError, LedgerError, SnapshotError, VaultError
from cloakroom.ports._private import _OpaqueRecord
from cloakroom.ports.payload import CanonicalPayload, is_sha256
from cloakroom.ports.types import (
    PolicyAction,
    RequestId,
    ReversibilityClass,
    SinkClass,
    SnapshotReceipt,
    VaultRevision,
)


def _valid_text(value: object, *, allow_empty: bool = False) -> bool:
    if type(value) is not str or (not allow_empty and not value.strip()):
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


@dataclass(frozen=True, slots=True, repr=False)
class ToolRequest:
    """Verified pins, typed transport identity, and cloaked canonical arguments."""

    session_id: str
    request_id: RequestId
    tx_id: str
    server_id: str
    tool_name: str
    structural_schema_hash: str
    binding_hash: str
    reversibility_class: ReversibilityClass
    sink_class: SinkClass
    cloaked_args: CanonicalPayload
    idempotency_nonce: str | None = None

    def __post_init__(self) -> None:
        if (
            not all(
                _valid_text(value)
                for value in (self.session_id, self.tx_id, self.server_id, self.tool_name)
            )
            or not (type(self.request_id) is int or _valid_text(self.request_id, allow_empty=True))
            or not is_sha256(self.structural_schema_hash)
            or not is_sha256(self.binding_hash)
            or type(self.reversibility_class) is not ReversibilityClass
            or type(self.sink_class) is not SinkClass
            or type(self.cloaked_args) is not CanonicalPayload
            or (self.idempotency_nonce is not None and not _valid_text(self.idempotency_nonce))
        ):
            raise LedgerError() from None

    @property
    def transport_key(self) -> tuple[str, RequestId]:
        """Return the session and request ID without coercing either ID type."""
        return self.session_id, self.request_id

    @property
    def semantic_key(self) -> tuple[str, str, str, str, CanonicalPayload]:
        """Return the immutable repeat identity inside this session and transaction."""
        return self.session_id, self.tx_id, self.server_id, self.tool_name, self.cloaked_args


@dataclass(frozen=True, slots=True, repr=False)
class PreparedCall:
    """Bind the reservation and policy disposition to one vault state and payload hash."""

    entry_id: str
    request: ToolRequest
    vault_revision: VaultRevision
    hydrated_payload_hash: str
    policy_action: PolicyAction

    def __post_init__(self) -> None:
        if (
            not _valid_text(self.entry_id)
            or type(self.request) is not ToolRequest
            or type(self.vault_revision) is not tuple
            or len(self.vault_revision) != 2
            or not _valid_text(self.vault_revision[0])
            or type(self.vault_revision[1]) is not int
            or self.vault_revision[1] < 0
            or not is_sha256(self.hydrated_payload_hash)
            or (
                self.policy_action is not PolicyAction.REQUIRE_APPROVAL
                and (
                    self.policy_action is not PolicyAction.ALLOW
                    or self.request.reversibility_class is ReversibilityClass.R4
                )
            )
        ):
            raise VaultError() from None


class SnapshotAuthorization(_OpaqueRecord):
    """Ledger-issued permission to resolve and capture one local R2 target."""

    __slots__ = ("call",)

    call: PreparedCall

    def __init__(self, call: PreparedCall) -> None:
        if (
            hasattr(self, "call")
            or type(call) is not PreparedCall
            or call.request.reversibility_class is not ReversibilityClass.R2
        ):
            raise LedgerError() from None
        object.__setattr__(self, "call", call)


class SnapshotTarget(_OpaqueRecord):
    """Private, resolved locator bound to a specific prepared R2 call."""

    __slots__ = ("_locator", "call", "kind")

    call: PreparedCall
    kind: Literal["fs", "sqlite"]
    _locator: str

    def __init__(
        self, authorization: SnapshotAuthorization, kind: Literal["fs", "sqlite"], locator: str
    ) -> None:
        if (
            hasattr(self, "call")
            or type(authorization) is not SnapshotAuthorization
            or type(kind) is not str
            or kind not in ("fs", "sqlite")
            or not _valid_text(locator)
            or "\x00" in locator
        ):
            raise SnapshotError() from None
        object.__setattr__(self, "call", authorization.call)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "_locator", locator)

    def locator_for_snapshot(self) -> str:
        """Return the locator for the trusted snapshot adapter."""
        return self._locator


@dataclass(frozen=True, slots=True, repr=False)
class ApprovalChallenge:
    """Expiring review challenge for one pending ledger entry."""

    call: PreparedCall
    expires_at: datetime

    def __post_init__(self) -> None:
        if (
            type(self.call) is not PreparedCall
            or self.call.policy_action is not PolicyAction.REQUIRE_APPROVAL
            or type(self.expires_at) is not datetime
            or self.expires_at.tzinfo is not UTC
        ):
            raise LedgerError() from None

    def is_expired(self, now: datetime) -> bool:
        """Use the same inclusive expiry check at decision and dispatch."""
        if type(now) is not datetime or now.tzinfo is not UTC:
            raise LedgerError() from None
        return now >= self.expires_at

    def matches(self, decision: ApprovalDecision) -> bool:
        return (
            type(decision) is ApprovalDecision
            and decision.entry_id == self.call.entry_id
            and compare_digest(decision.hydrated_payload_hash, self.call.hydrated_payload_hash)
        )


class ApprovalDecision(_OpaqueRecord):
    """Decision from the authenticated local review channel."""

    __slots__ = ("approved", "approver", "entry_id", "hydrated_payload_hash")

    entry_id: str
    hydrated_payload_hash: str
    approver: str
    approved: bool

    def __init__(
        self, entry_id: str, hydrated_payload_hash: str, approver: str, approved: bool
    ) -> None:
        if (
            hasattr(self, "entry_id")
            or not _valid_text(entry_id)
            or not is_sha256(hydrated_payload_hash)
            or not _valid_text(approver)
            or type(approved) is not bool
        ):
            raise LedgerError() from None
        object.__setattr__(self, "entry_id", entry_id)
        object.__setattr__(self, "hydrated_payload_hash", hydrated_payload_hash)
        object.__setattr__(self, "approver", approver)
        object.__setattr__(self, "approved", approved)


@dataclass(frozen=True, slots=True, repr=False)
class DispatchRequest:
    """Prepared call and any required snapshot proof for durable authorization."""

    call: PreparedCall
    snapshot: SnapshotReceipt | None = None

    def __post_init__(self) -> None:
        if type(self.call) is not PreparedCall:
            raise LedgerError() from None
        receipt = self.snapshot
        if self.call.request.reversibility_class is ReversibilityClass.R2:
            if (
                type(receipt) is not SnapshotReceipt
                or type(receipt.entry_id) is not str
                or receipt.entry_id != self.call.entry_id
                or type(receipt.hydrated_payload_hash) is not str
                or receipt.hydrated_payload_hash != self.call.hydrated_payload_hash
                or type(receipt.snapshot_kind) is not str
                or receipt.snapshot_kind not in ("fs", "sqlite")
                or not _valid_text(receipt.pre_snapshot_ref)
                or not is_sha256(receipt.pre_checksum)
            ):
                raise LedgerError() from None
        elif receipt is not None:
            raise LedgerError() from None


class DispatchAuthorization(_OpaqueRecord):
    """In-process handoff issued by the ledger only after durable DISPATCHED."""

    __slots__ = ("__weakref__", "_handoff_lock", "_used", "_verify_authority", "request")

    request: DispatchRequest
    _handoff_lock: LockType
    _used: bool
    _verify_authority: Callable[[DispatchAuthorization], None] | None

    def __init__(
        self,
        request: DispatchRequest,
        *,
        verify_authority: Callable[[DispatchAuthorization], None] | None = None,
    ) -> None:
        if hasattr(self, "request") or type(request) is not DispatchRequest:
            raise LedgerError() from None
        object.__setattr__(self, "request", request)
        object.__setattr__(self, "_handoff_lock", Lock())
        object.__setattr__(self, "_used", False)
        object.__setattr__(self, "_verify_authority", verify_authority)

    def verify_payload(self, payload: CanonicalPayload) -> None:
        """Verify the rehydrated payload against the accepted digest."""
        if type(payload) is not CanonicalPayload or not compare_digest(
            self.request.call.hydrated_payload_hash, payload.sha256
        ):
            raise DispatcherError() from None

    def arguments_for_handoff(self, payload: CanonicalPayload) -> bytes:
        """Consume this authorization once and return the exact downstream bytes."""
        self.verify_payload(payload)
        with self._handoff_lock:
            if self._used:
                raise DispatcherError() from None
            if self._verify_authority is not None:
                self._verify_authority(self)
            object.__setattr__(self, "_used", True)
            return payload.as_bytes()
