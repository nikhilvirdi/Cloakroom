"""Typed operations for the durable, append-only execution ledger."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Protocol

from cloakroom.errors import LedgerError
from cloakroom.ports.execution import (
    ApprovalChallenge,
    ApprovalDecision,
    DispatchAuthorization,
    DispatchRequest,
    PreparedCall,
    SnapshotAuthorization,
    ToolRequest,
    _valid_text,
)
from cloakroom.ports.payload import CheckedJson, is_sha256
from cloakroom.ports.types import RequestId, WalEntry, WalStatus


class ReservationStatus(StrEnum):
    RESERVED = "RESERVED"
    EXISTING = "EXISTING"
    DUPLICATE = "DUPLICATE"


@dataclass(frozen=True, slots=True)
class ReservationResult:
    """New dispatch candidate, existing request receipt, or semantic duplicate."""

    status: ReservationStatus
    entry_id: str

    def __post_init__(self) -> None:
        if type(self.status) is not ReservationStatus or not _valid_text(self.entry_id):
            raise LedgerError() from None


@dataclass(frozen=True, slots=True)
class DispatchOutcome:
    """Outcome of a durable dispatch or an uncertain-result reconciliation."""

    entry_id: str
    status: Literal[WalStatus.COMMITTED, WalStatus.FAILED, WalStatus.UNCERTAIN]
    post_checksum: str | None = None

    def __post_init__(self) -> None:
        if (
            not _valid_text(self.entry_id)
            or type(self.status) is not WalStatus
            or self.status not in (WalStatus.COMMITTED, WalStatus.FAILED, WalStatus.UNCERTAIN)
            or (
                self.post_checksum is not None
                and (self.status is not WalStatus.COMMITTED or not is_sha256(self.post_checksum))
            )
        ):
            raise LedgerError() from None


class LedgerPort(Protocol):
    """Durable operations with atomic checks and append-only state transitions.

    Read trusted UTC within the serialized transition for each deadline check.
    """

    def reserve_request(self, request: ToolRequest) -> ReservationResult:
        """Atomically check retries and reserve at most one mutating call.

        For R2-R4 use the transport and semantic keys. Return the
        existing receipt for an identical retry and reject conflicting reuse of
        an active ID. Preserve the ID type when storing transport keys. Return the
        prior receipt for a committed duplicate unless a fresh validated repeat
        nonce is supplied. Reserve that nonce in the same transaction. Uncertain
        outcomes require reconciliation. R0 and R1 receive fresh reservations.
        Only RESERVED may start execution.
        """
        ...

    def deny_request(self, entry_id: str) -> WalEntry:
        """Persist a policy denial from RESERVED without creating an approval."""
        ...

    def record_prepared(self, call: PreparedCall) -> WalEntry:
        """Bind the verified payload and an ALLOW disposition to the reservation."""
        ...

    def request_approval(self, challenge: ApprovalChallenge) -> WalEntry:
        """Persist one future-dated challenge for the exact reserved call."""
        ...

    def resolve_approval(self, decision: ApprovalDecision) -> WalEntry:
        """Atomically record one matching decision from AWAITING_APPROVAL.

        Require the bound digest and an unexpired challenge. At or after the
        deadline record DENIED. A mismatched digest grants no authority.
        """
        ...

    def authorize_snapshot(self, call: PreparedCall) -> SnapshotAuthorization:
        """Check the exact R2 reservation and any live approval for local capture.

        Leave approval consumption to durable dispatch authorization.
        """
        ...

    def authorize_dispatch(self, request: DispatchRequest) -> DispatchAuthorization:
        """Atomically validate the reservation, consume approval, and flush DISPATCHED.

        Compare the prepared binding and exact reserved request, enforce the
        recorded policy disposition and matching unexpired approval if required,
        and require a current, authenticated pre-state receipt for R2. Return authorization only
        after the durable append. Repeats and invalid transitions cannot return
        another authorization.
        """
        ...

    def expire_approvals(self) -> tuple[WalEntry, ...]:
        """Append DENIED for expired challenges with no consumed dispatch authorization."""
        ...

    def record_outcome(self, outcome: DispatchOutcome) -> WalEntry:
        """Append a terminal or uncertain outcome for DISPATCHED.

        A committed R2 call requires a verified post-state checksum.
        """
        ...

    def reconcile_uncertain(self, outcome: DispatchOutcome) -> WalEntry:
        """Resolve UNCERTAIN to COMMITTED or FAILED using trusted reconciliation evidence."""
        ...

    def record_cloaked_result(self, entry_id: str, result: CheckedJson) -> WalEntry:
        """Append only a checked cloaked result for an already recorded outcome."""
        ...

    def record_compensation(
        self,
        entry_id: str,
        status: Literal[
            WalStatus.COMPENSATED, WalStatus.COMPENSATION_CONFLICT, WalStatus.COMPENSATION_FAILED
        ],
    ) -> WalEntry:
        """Append the verified result of a compensation attempt on a committed entry.

        ``entry_id`` may be the request id or the id of any of its ledger rows.
        """
        ...

    def rebind_prepared(self, old: PreparedCall, new: PreparedCall) -> WalEntry:
        """Advance an approval-bound call to a newer vault revision with an identical payload.

        Allowed only for the same request, policy, vault generation and hydrated payload hash,
        while the approval is unexpired and the call has not dispatched. Appends a signed
        same-status row; any mismatch raises and leaves the approval untouched.
        """
        ...

    def get_entry(self, entry_id: str) -> WalEntry | None:
        """Return the latest row of a request, or None if the ledger has never seen the id.

        Carries the status and, once recorded, the cloaked result for ``inspect_status``.
        """
        ...

    def open_approvals(self) -> tuple[ApprovalChallenge, ...]:
        """Rebuild the unexpired, undispatched approvals (awaiting or approved) from the ledger."""
        ...

    def recent_entries(self, limit: int = 100, before_seq: int | None = None) -> list[WalEntry]:
        """Return the latest row of each request, newest first, for read-only timelines.

        ``limit`` is clamped to 1..500. ``before_seq`` pages backwards: only rows with a
        smaller sequence number are returned. Nothing here changes authorization state.
        """
        ...

    def committed_r2_entries(self, tx_id: str) -> list[WalEntry]:
        """Return the latest committed, snapshot-backed R2 row per request in a transaction.

        Rows are ordered by sequence number and carry the session that issued them, so a
        caller decides whose transactions it may undo. Compensated rows are excluded.
        """
        ...

    def check_inflight_retry(self, session_id: str, jsonrpc_req_id: RequestId) -> WalEntry | None:
        """Return the latest unresolved R2-R4 entry for this transport request, if any."""
        ...

    def recover_on_startup(self) -> list[WalEntry]:
        """Mark DISPATCHED as UNCERTAIN and expire approvals without retrying dispatch."""
        ...

    def verify_chain(self) -> tuple[bool, str | None]:
        """Verify the complete ledger hash chain and signatures."""
        ...

    def get_trusted_contacts(self) -> frozenset[str]:
        """Read user-promoted trusted contacts."""
        ...

    def promote_trusted_contact(self, address: str, approver: str) -> None:
        """Promote a trusted contact from the authenticated local user channel."""
        ...
