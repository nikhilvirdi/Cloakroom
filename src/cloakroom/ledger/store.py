"""LedgerStore implementing LedgerPort with append-only signed WAL."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from threading import Lock, RLock
from time import monotonic, time
from typing import Any, Literal, cast
from uuid import uuid4
from weakref import WeakValueDictionary

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.configuration.private_paths import _check_private, _create_private_directory
from cloakroom.errors import LedgerError, VaultError
from cloakroom.ledger.schema import get_connection, initialize_ledger_db
from cloakroom.ledger.signing import compute_entry_hash, sign_entry, verify_signature
from cloakroom.ledger.signing import verify_chain as _verify_chain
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
from cloakroom.ports.ledger import DispatchOutcome, ReservationResult, ReservationStatus
from cloakroom.ports.payload import CanonicalPayload, CheckedJson, render_lossless_json
from cloakroom.ports.types import (
    PolicyAction,
    RequestId,
    ReversibilityClass,
    SinkClass,
    SnapshotReceipt,
    VaultRevision,
    WalEntry,
    WalStatus,
)

_TRANSITIONS = {
    WalStatus.RESERVED: (
        WalStatus.RESERVED,
        WalStatus.AWAITING_APPROVAL,
        WalStatus.DISPATCHED,
        WalStatus.DENIED,
    ),
    WalStatus.AWAITING_APPROVAL: (WalStatus.APPROVED, WalStatus.DISPATCHED, WalStatus.DENIED),
    WalStatus.APPROVED: (WalStatus.DISPATCHED, WalStatus.DENIED),
    WalStatus.DISPATCHED: (WalStatus.COMMITTED, WalStatus.UNCERTAIN, WalStatus.FAILED),
    WalStatus.UNCERTAIN: (WalStatus.COMMITTED, WalStatus.FAILED),
    WalStatus.COMMITTED: (
        WalStatus.COMPENSATED,
        WalStatus.COMPENSATION_CONFLICT,
        WalStatus.COMPENSATION_FAILED,
    ),
}


_MUTATING = frozenset({ReversibilityClass.R2, ReversibilityClass.R3, ReversibilityClass.R4})
_ACTIVE_STATES = "'RESERVED', 'AWAITING_APPROVAL', 'APPROVED', 'DISPATCHED', 'UNCERTAIN'"
_LATEST = """
NOT EXISTS (
    SELECT 1 FROM wal_entries latest
    WHERE latest.request_entry_id = COALESCE(e.request_entry_id, e.entry_id)
      AND latest.seq_no > e.seq_no
)
"""


@dataclass(frozen=True, slots=True, repr=False)
class _Execution:
    """Signed execution state stored with its append-only event."""

    server_id: str
    tool_name: str
    nonce: str | None
    policy: str | None = None
    vault_generation: str | None = None
    vault_revision: int | None = None
    expires_at: str | None = None
    approver: str | None = None
    snapshot_kind: str | None = None

    def encode(self) -> str:
        return json.dumps(asdict(self), separators=(",", ":"), sort_keys=True)

    @classmethod
    def read(cls, row: sqlite3.Row) -> _Execution:
        if row["execution_json"] is None:
            raise LedgerError() from None
        return cls(**json.loads(row["execution_json"]))

    def bind(self, call: PreparedCall, deadline: datetime | None = None) -> _Execution:
        generation, revision = call.vault_revision
        return replace(
            self,
            policy=call.policy_action.value,
            vault_generation=generation,
            vault_revision=revision,
            expires_at=deadline.isoformat() if deadline else None,
        )

    def expired(self, now: datetime) -> bool:
        return self.expires_at is not None and now >= datetime.fromisoformat(self.expires_at)

    def matches(self, row: sqlite3.Row, request: ToolRequest) -> bool:
        return (
            self.server_id == request.server_id
            and self.tool_name == request.tool_name
            and self.nonce == request.idempotency_nonce
            and row["session_id"] == request.session_id
            and row["tx_id"] == request.tx_id
            and row["jsonrpc_req_id"] == _encode_request_id(request.request_id)
            and row["structural_schema_hash"] == request.structural_schema_hash
            and row["binding_hash"] == request.binding_hash
            and row["reversibility_class"] == request.reversibility_class
            and row["sink_class"] == request.sink_class
            and row["cloaked_args_json"].encode("utf-8") == request.cloaked_args.as_bytes()
        )

    def require_call(self, row: sqlite3.Row, call: PreparedCall) -> None:
        revision: VaultRevision | None = (
            (self.vault_generation, self.vault_revision)
            if self.vault_generation is not None and self.vault_revision is not None
            else None
        )
        expected = row["hydrated_payload_hash"]
        if (
            not self.matches(row, call.request)
            or self.policy != call.policy_action
            or call.vault_revision != revision
            or type(expected) is not str
            or not compare_digest(expected, call.hydrated_payload_hash)
        ):
            raise LedgerError() from None


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _semantic_key(request: ToolRequest) -> str:
    return sha256(
        render_lossless_json(
            [
                request.session_id,
                request.tx_id,
                request.server_id,
                request.tool_name,
                request.cloaked_args.sha256,
            ]
        )
    ).hexdigest()


def _encode_request_id(request_id: RequestId) -> str:
    if type(request_id) is int:
        return f"i:{request_id}"
    if type(request_id) is str:
        return "s:" + request_id
    raise LedgerError() from None


def _decode_request_id(encoded: str) -> RequestId:
    if encoded.startswith("i:"):
        try:
            return int(encoded[2:])
        except ValueError:
            raise LedgerError() from None
    if encoded.startswith("s:"):
        return encoded[2:]
    return encoded


# While a process holds a ledger open it re-verifies only what was appended since the last
# verification, plus the last verified entry itself. The whole chain is verified again when the
# store is opened, by ``verify_chain``, and at least this often. See docs/DECISIONS.md.
FULL_VERIFY_SECONDS = 300.0
_GENESIS = "0" * 64


@dataclass(frozen=True, slots=True)
class _Verified:
    seq_no: int  # 0 when the ledger was empty
    entry_hash: str
    full_at: float  # monotonic time of the last complete verification


class LedgerStore:
    """Append-only signed WAL ledger with crash recovery."""

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        clock: Callable[[], datetime] = _utc_now,
        verify_snapshot_receipt: Callable[[PreparedCall, SnapshotReceipt], bool] | None = None,
        reuse_connection: bool = False,
    ) -> None:
        """Open (creating if needed) the ledger.

        By default every transaction opens its own connection. A long-running owner (the
        daemon) passes ``reuse_connection=True`` to keep one connection for its lifetime, which
        avoids re-opening the database and its write-ahead log for each of the several
        transactions a single call makes. Every commit still uses the ledger's own
        ``synchronous`` setting, so durability is unchanged. The owner must call ``close()``.
        """
        self._reuse_connection = reuse_connection
        self._shared: sqlite3.Connection | None = None
        self._shared_lock = RLock()
        self._db_path = (RuntimePaths().ledger_db if db_path is None else db_path).absolute()
        self._clock = clock
        self._verify_snapshot_receipt = verify_snapshot_receipt
        self._handoff_lock = Lock()
        self._verify_lock = Lock()
        self._verified: _Verified | None = None
        self._handoffs: WeakValueDictionary[str, DispatchAuthorization] = WeakValueDictionary()
        try:
            if db_path is None:
                _create_private_directory(self._db_path.parent)
                _check_private(self._db_path.parent, directory=True)
            else:
                self._db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with suppress(FileExistsError):
                os.close(os.open(self._db_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            stat = self._db_path.lstat()
            if self._db_path.is_symlink() or stat.st_nlink != 1 or not self._db_path.is_file():
                raise LedgerError() from None
            if db_path is None:
                _check_private(self._db_path)
            initialize_ledger_db(self._db_path)
        except (sqlite3.Error, OSError, ValueError, VaultError):
            raise LedgerError() from None

    def _now(self) -> datetime:
        now = self._clock()
        if type(now) is not datetime or now.tzinfo is not UTC:
            raise LedgerError() from None
        return now

    def close(self) -> None:
        """Release the reused connection, if any. Safe to call more than once."""
        with self._shared_lock:
            shared, self._shared = self._shared, None
            if shared is not None:
                shared.close()

    @contextmanager
    def _read(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            if self._reuse_connection:
                with self._shared_lock:
                    if self._shared is None:
                        self._shared = get_connection(self._db_path, shared=True)
                    conn = self._shared
                    with conn:
                        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                        self._require_chain(conn)
                        yield conn
            else:
                with closing(get_connection(self._db_path)) as conn, conn:
                    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                    self._require_chain(conn)
                    yield conn
        except (KeyError, TypeError, ValueError, OSError, sqlite3.Error):
            raise LedgerError() from None

    def _require_chain(self, conn: sqlite3.Connection) -> None:
        """Refuse to use a ledger whose signed chain does not verify.

        A complete verification runs when none is cached or the cache is older than
        ``FULL_VERIFY_SECONDS``. Otherwise the last verified entry is re-verified in full, the
        rows up to it must still be contiguous, and only the entries after it are verified.
        """
        with self._verify_lock:
            now = monotonic()
            known = self._verified
            if known is None or now - known.full_at >= FULL_VERIFY_SECONDS:
                rows = [
                    dict(row) for row in conn.execute("SELECT * FROM wal_entries ORDER BY seq_no")
                ]
                if not _verify_chain(rows)[0]:
                    self._verified = None
                    raise LedgerError() from None
                last = rows[-1]["entry_hash"] if rows else ""
                self._verified = _Verified(len(rows), last, now)
                return
            if known.seq_no:
                head = conn.execute(
                    "SELECT * FROM wal_entries WHERE seq_no = ?", (known.seq_no,)
                ).fetchone()
                contiguous = conn.execute(
                    "SELECT COUNT(*) FROM wal_entries WHERE seq_no <= ?", (known.seq_no,)
                ).fetchone()[0]
                if (
                    head is None
                    or contiguous != known.seq_no
                    or head["entry_hash"] != known.entry_hash
                    or not _verify_chain(
                        [dict(head)], start_seq=known.seq_no, prev_hash=head["prev_hash"]
                    )[0]
                ):
                    self._verified = None
                    raise LedgerError() from None
            tail = [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM wal_entries WHERE seq_no > ? ORDER BY seq_no", (known.seq_no,)
                )
            ]
            if not _verify_chain(
                tail, start_seq=known.seq_no + 1, prev_hash=known.entry_hash or _GENESIS
            )[0]:
                self._verified = None
                raise LedgerError() from None
            if tail:
                self._verified = _Verified(
                    tail[-1]["seq_no"], tail[-1]["entry_hash"], known.full_at
                )

    @staticmethod
    def _latest(conn: sqlite3.Connection, entry_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM wal_entries WHERE entry_id = ? OR request_entry_id = ? "
            "ORDER BY seq_no DESC LIMIT 1",
            (entry_id, entry_id),
        ).fetchone()
        if row is None or (row["request_entry_id"] or row["entry_id"]) != entry_id:
            raise LedgerError() from None
        return cast(sqlite3.Row, row)

    def reserve_request(self, request: ToolRequest) -> ReservationResult:
        if type(request) is not ToolRequest:
            raise LedgerError() from None
        with self._write() as conn:
            semantic = None
            if request.reversibility_class in _MUTATING:
                semantic = _semantic_key(request)
                current = conn.execute(
                    f"SELECT e.* FROM wal_entries e WHERE session_id = ? AND jsonrpc_req_id = ? "
                    f"AND reversibility_class IN ('R2','R3','R4') "
                    f"AND status IN ({_ACTIVE_STATES}) AND {_LATEST} ORDER BY seq_no DESC LIMIT 1",
                    (request.session_id, _encode_request_id(request.request_id)),
                ).fetchone()
                if current is not None:
                    if not _Execution.read(current).matches(current, request):
                        raise LedgerError() from None
                    return ReservationResult(
                        ReservationStatus.EXISTING,
                        current["request_entry_id"] or current["entry_id"],
                    )
                # A different transport ID or fresh repeat nonce cannot bypass reconciliation.
                unresolved = conn.execute(
                    f"SELECT e.entry_id FROM wal_entries e WHERE semantic_dedup_key = ? "
                    f"AND status IN ({_ACTIVE_STATES}) AND {_LATEST} LIMIT 1",
                    (semantic,),
                ).fetchone()
                if unresolved:
                    raise LedgerError() from None
                duplicate = conn.execute(
                    "SELECT entry_id FROM wal_entries WHERE semantic_dedup_key = ? "
                    "AND status = 'COMMITTED' ORDER BY seq_no DESC LIMIT 1",
                    (semantic,),
                ).fetchone()
                nonce = request.idempotency_nonce
                if nonce is None:
                    if duplicate:
                        return ReservationResult(ReservationStatus.DUPLICATE, duplicate["entry_id"])
                elif conn.execute(
                    "SELECT 1 FROM wal_entries WHERE request_entry_id IS NULL "
                    "AND session_id = ? AND tx_id = ? AND json_extract(execution_json, '$.nonce') = ?",
                    (request.session_id, request.tx_id, nonce),
                ).fetchone():
                    raise LedgerError() from None
            trace = uuid4().hex
            receipt = self._append(
                conn,
                {
                    "session_id": request.session_id,
                    "tx_id": request.tx_id,
                    "jsonrpc_req_id": request.request_id,
                    "traceparent": f"00-{trace}-{uuid4().hex[:16]}-01",
                    "tool_id": f"{request.server_id}.{request.tool_name}",
                    "structural_schema_hash": request.structural_schema_hash,
                    "binding_hash": request.binding_hash,
                    "reversibility_class": request.reversibility_class,
                    "sink_class": request.sink_class,
                    "cloaked_args_json": request.cloaked_args.as_bytes().decode("utf-8"),
                    "semantic_dedup_key": semantic,
                    "status": WalStatus.RESERVED,
                    "execution_json": _Execution(
                        request.server_id,
                        request.tool_name,
                        request.idempotency_nonce,
                    ).encode(),
                },
            )
            return ReservationResult(ReservationStatus.RESERVED, receipt.entry_id)

    def deny_request(self, entry_id: str) -> WalEntry:
        with self._write() as conn:
            row = self._latest(conn, entry_id)
            if row["status"] != WalStatus.RESERVED:
                raise LedgerError() from None
            _Execution.read(row)
            return self._transition(conn, row, WalStatus.DENIED, {})

    def record_prepared(self, call: PreparedCall) -> WalEntry:
        if type(call) is not PreparedCall or call.policy_action is not PolicyAction.ALLOW:
            raise LedgerError() from None
        return self._prepare_transition(call, None)

    def request_approval(self, challenge: ApprovalChallenge) -> WalEntry:
        if type(challenge) is not ApprovalChallenge:
            raise LedgerError() from None
        return self._prepare_transition(challenge.call, challenge.expires_at)

    def _prepare_transition(self, call: PreparedCall, deadline: datetime | None) -> WalEntry:
        with self._write() as conn:
            row = self._latest(conn, call.entry_id)
            state = _Execution.read(row)
            if (
                row["status"] != WalStatus.RESERVED
                or state.policy is not None
                or not state.matches(row, call.request)
                or (deadline is not None and deadline <= self._now())
            ):
                raise LedgerError() from None
            return self._transition(
                conn,
                row,
                WalStatus.AWAITING_APPROVAL if deadline is not None else WalStatus.RESERVED,
                {
                    "execution_json": state.bind(call, deadline).encode(),
                    "hydrated_payload_hash": call.hydrated_payload_hash,
                },
            )

    def resolve_approval(self, decision: ApprovalDecision) -> WalEntry:
        if type(decision) is not ApprovalDecision:
            raise LedgerError() from None
        with self._write() as conn:
            row = self._latest(conn, decision.entry_id)
            state = _Execution.read(row)
            expected = row["hydrated_payload_hash"]
            if row["status"] != WalStatus.AWAITING_APPROVAL or type(expected) is not str:
                raise LedgerError() from None
            if state.expired(self._now()):
                return self._transition(conn, row, WalStatus.DENIED, {})
            if not compare_digest(expected, decision.hydrated_payload_hash):
                raise LedgerError() from None
            return self._transition(
                conn,
                row,
                WalStatus.APPROVED if decision.approved else WalStatus.DENIED,
                {"execution_json": replace(state, approver=decision.approver).encode()},
            )

    def rebind_prepared(self, old: PreparedCall, new: PreparedCall) -> WalEntry:
        """Move an approval-bound call to a newer vault revision without changing its meaning.

        The approval covers the hash of the exact hydrated bytes, not the vault revision, so
        another call advancing the vault must not void it. Rebinding is therefore allowed only
        while the call is still awaiting or holding an unexpired approval, for the same request,
        policy, generation and payload hash, and only forward in revision. Anything else fails.
        """
        if (
            type(old) is not PreparedCall
            or type(new) is not PreparedCall
            or old.entry_id != new.entry_id
            or old.request != new.request
            or old.policy_action is not PolicyAction.REQUIRE_APPROVAL
            or new.policy_action is not old.policy_action
            or not compare_digest(old.hydrated_payload_hash, new.hydrated_payload_hash)
            or old.vault_revision[0] != new.vault_revision[0]
            or new.vault_revision[1] < old.vault_revision[1]
        ):
            raise LedgerError() from None
        with self._write() as conn:
            row = self._latest(conn, old.entry_id)
            state = _Execution.read(row)
            state.require_call(row, old)  # the ledger still holds exactly what `old` describes
            if row["status"] not in (
                WalStatus.AWAITING_APPROVAL,
                WalStatus.APPROVED,
            ) or state.expired(self._now()):
                raise LedgerError() from None
            return self._transition(
                conn,
                row,
                WalStatus(row["status"]),
                {"execution_json": replace(state, vault_revision=new.vault_revision[1]).encode()},
                same_status=True,
            )

    def verify_preview(self, challenge: ApprovalChallenge) -> None:
        if type(challenge) is not ApprovalChallenge:
            raise LedgerError() from None
        with self._read() as conn:
            row = self._latest(conn, challenge.call.entry_id)
            state = _Execution.read(row)
            state.require_call(row, challenge.call)
            if (
                row["status"] != WalStatus.AWAITING_APPROVAL
                or state.expires_at != challenge.expires_at.isoformat()
                or state.expired(self._now())
            ):
                raise LedgerError() from None

    def _ready(
        self, conn: sqlite3.Connection, call: PreparedCall
    ) -> tuple[sqlite3.Row, _Execution]:
        row = self._latest(conn, call.entry_id)
        state = _Execution.read(row)
        state.require_call(row, call)
        status = (
            WalStatus.APPROVED
            if call.policy_action is PolicyAction.REQUIRE_APPROVAL
            else WalStatus.RESERVED
        )
        if row["status"] != status or state.expired(self._now()):
            raise LedgerError() from None
        return row, state

    def authorize_snapshot(self, call: PreparedCall) -> SnapshotAuthorization:
        result = SnapshotAuthorization(call)
        self.verify_snapshot(result)
        return result

    def verify_snapshot(self, authorization: SnapshotAuthorization) -> None:
        if type(authorization) is not SnapshotAuthorization:
            raise LedgerError() from None
        with self._read() as conn:
            self._ready(conn, authorization.call)

    def authorize_dispatch(self, request: DispatchRequest) -> DispatchAuthorization:
        if type(request) is not DispatchRequest:
            raise LedgerError() from None
        call = request.call
        authorized = False
        with self._write() as conn:
            row = self._latest(conn, call.entry_id)
            state = _Execution.read(row)
            state.require_call(row, call)
            status = (
                WalStatus.APPROVED
                if call.policy_action is PolicyAction.REQUIRE_APPROVAL
                else WalStatus.RESERVED
            )
            if row["status"] != status:
                raise LedgerError() from None
            expired = state.expired(self._now())
            fields: dict[str, object] = {}
            snapshot = request.snapshot
            if snapshot is not None and not expired:
                verifier = self._verify_snapshot_receipt
                try:
                    authentic = verifier is not None and verifier(call, snapshot) is True
                except Exception:
                    authentic = False
                if not authentic:
                    raise LedgerError() from None
                fields = {
                    "pre_snapshot_ref": snapshot.pre_snapshot_ref,
                    "pre_checksum": snapshot.pre_checksum,
                    "execution_json": replace(state, snapshot_kind=snapshot.snapshot_kind).encode(),
                }
            if expired or state.expired(self._now()):
                self._transition(conn, row, WalStatus.DENIED, {})
            else:
                self._transition(conn, row, WalStatus.DISPATCHED, fields)
                authorized = True
        if not authorized:
            raise LedgerError() from None
        # The write context commits with synchronous=FULL before this handoff exists.
        authorization = DispatchAuthorization(request, verify_authority=self._consume_handoff)
        with self._handoff_lock:
            self._handoffs[call.entry_id] = authorization
        return authorization

    def _consume_handoff(self, authorization: DispatchAuthorization) -> None:
        self.verify_dispatch(authorization)
        with self._handoff_lock:
            del self._handoffs[authorization.request.call.entry_id]

    def verify_dispatch(self, authorization: DispatchAuthorization) -> None:
        if type(authorization) is not DispatchAuthorization:
            raise LedgerError() from None
        call = authorization.request.call
        with self._handoff_lock:
            if self._handoffs.get(call.entry_id) is not authorization:
                raise LedgerError() from None
        with self._read() as conn:
            row = self._latest(conn, call.entry_id)
            state = _Execution.read(row)
            state.require_call(row, call)
            if row["status"] != WalStatus.DISPATCHED or state.expired(self._now()):
                raise LedgerError() from None

    def _expire(self, conn: sqlite3.Connection) -> tuple[WalEntry, ...]:
        now = self._now()
        rows = conn.execute(
            f"SELECT e.* FROM wal_entries e WHERE status IN ('AWAITING_APPROVAL','APPROVED') "
            f"AND execution_json IS NOT NULL AND {_LATEST} ORDER BY seq_no"
        ).fetchall()
        return tuple(
            self._transition(conn, row, WalStatus.DENIED, {})
            for row in rows
            if _Execution.read(row).expired(now)
        )

    def expire_approvals(self) -> tuple[WalEntry, ...]:
        with self._write() as conn:
            return self._expire(conn)

    def record_outcome(self, outcome: DispatchOutcome) -> WalEntry:
        return self._record_outcome(outcome, WalStatus.DISPATCHED)

    def reconcile_uncertain(self, outcome: DispatchOutcome) -> WalEntry:
        return self._record_outcome(outcome, WalStatus.UNCERTAIN)

    def _record_outcome(self, outcome: DispatchOutcome, previous: WalStatus) -> WalEntry:
        if type(outcome) is not DispatchOutcome:
            raise LedgerError() from None
        with self._write() as conn:
            row = self._latest(conn, outcome.entry_id)
            _Execution.read(row)
            if row["status"] != previous or (
                row["reversibility_class"] == ReversibilityClass.R2
                and outcome.status is WalStatus.COMMITTED
                and outcome.post_checksum is None
            ):
                raise LedgerError() from None
            return self._transition(
                conn, row, outcome.status, {"post_checksum": outcome.post_checksum}
            )

    def record_cloaked_result(self, entry_id: str, result: CheckedJson) -> WalEntry:
        if type(result) is not CheckedJson:
            raise LedgerError() from None
        with self._write() as conn:
            row = self._latest(conn, entry_id)
            _Execution.read(row)
            status = WalStatus(row["status"])
            if (
                status not in (WalStatus.COMMITTED, WalStatus.FAILED, WalStatus.UNCERTAIN)
                or row["cloaked_result_json"] is not None
            ):
                raise LedgerError() from None
            return self._transition(
                conn, row, status, {"cloaked_result_json": result.as_json()}, same_status=True
            )

    @staticmethod
    def _request_id(conn: sqlite3.Connection, entry_id: str) -> str:
        """Resolve a request id or any of its transition row ids to the request id."""
        found = conn.execute(
            "SELECT COALESCE(request_entry_id, entry_id) FROM wal_entries WHERE entry_id = ?",
            (entry_id,),
        ).fetchone()
        if found is None:
            raise LedgerError() from None
        return str(found[0])

    def record_compensation(
        self,
        entry_id: str,
        status: Literal[
            WalStatus.COMPENSATED, WalStatus.COMPENSATION_CONFLICT, WalStatus.COMPENSATION_FAILED
        ],
    ) -> WalEntry:
        with self._write() as conn:
            row = self._latest(conn, self._request_id(conn, entry_id))
            _Execution.read(row)
            if (
                row["status"] != WalStatus.COMMITTED
                or row["reversibility_class"] not in (ReversibilityClass.R2, ReversibilityClass.R3)
                or type(status) is not WalStatus
                or status not in _TRANSITIONS[WalStatus.COMMITTED]
            ):
                raise LedgerError() from None
            return self._transition(conn, row, status, {})

    def check_inflight_retry(self, session_id: str, jsonrpc_req_id: RequestId) -> WalEntry | None:
        """Check for in-flight retry by JSON-RPC request ID.

        Only applies to mutating classes R2-R4; R0 always returns None.

        Args:
            session_id: Session identifier
            jsonrpc_req_id: JSON-RPC request ID

        Returns:
            Existing WalEntry if found, None otherwise
        """
        with closing(get_connection(self._db_path)) as conn:
            cursor = conn.execute(
                """
                SELECT e.* FROM wal_entries e
                WHERE session_id = ? AND jsonrpc_req_id = ?
                  AND reversibility_class IN ('R2', 'R3', 'R4')
                  AND status IN ('RESERVED', 'AWAITING_APPROVAL', 'APPROVED', 'DISPATCHED', 'UNCERTAIN')
                  AND NOT EXISTS (
                      SELECT 1 FROM wal_entries latest
                      WHERE latest.request_entry_id = COALESCE(e.request_entry_id, e.entry_id)
                      AND latest.seq_no > e.seq_no
                  )
                ORDER BY seq_no DESC
                LIMIT 1
                """,
                (session_id, _encode_request_id(jsonrpc_req_id)),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return self._row_to_entry(row)

    def get_entry(self, entry_id: str) -> WalEntry | None:
        """Latest row of a request, found by its request id or any of its row ids."""
        if type(entry_id) is not str or not entry_id:
            raise LedgerError() from None
        with self._read() as conn:
            try:
                row = self._latest(conn, self._request_id(conn, entry_id))
            except LedgerError:
                return None
            return self._row_to_entry(row)

    def open_approvals(self) -> tuple[ApprovalChallenge, ...]:
        """Rebuild every unexpired, undispatched approval from the signed ledger.

        Covers calls still awaiting a decision and calls already approved but not yet
        dispatched, so a restarted daemon (or the Control Room) can pick them up.
        """
        with self._read() as conn:
            rows = conn.execute(
                f"SELECT e.* FROM wal_entries e WHERE e.status IN ('AWAITING_APPROVAL','APPROVED') "
                f"AND e.execution_json IS NOT NULL AND {_LATEST} ORDER BY e.seq_no"
            ).fetchall()
            now = self._now()
            challenges: list[ApprovalChallenge] = []
            for row in rows:
                state = _Execution.read(row)
                if (
                    state.policy != PolicyAction.REQUIRE_APPROVAL.value
                    or state.expires_at is None
                    or state.vault_generation is None
                    or state.vault_revision is None
                    or row["hydrated_payload_hash"] is None
                    or state.expired(now)
                ):
                    continue
                request = ToolRequest(
                    row["session_id"],
                    _decode_request_id(row["jsonrpc_req_id"]),
                    row["tx_id"],
                    state.server_id,
                    state.tool_name,
                    row["structural_schema_hash"],
                    row["binding_hash"],
                    ReversibilityClass(row["reversibility_class"]),
                    SinkClass(row["sink_class"]),
                    CanonicalPayload(row["cloaked_args_json"]),
                    state.nonce,
                )
                call = PreparedCall(
                    row["request_entry_id"] or row["entry_id"],
                    request,
                    (state.vault_generation, state.vault_revision),
                    row["hydrated_payload_hash"],
                    PolicyAction.REQUIRE_APPROVAL,
                )
                challenges.append(ApprovalChallenge(call, datetime.fromisoformat(state.expires_at)))
            return tuple(challenges)

    def recent_entries(self, limit: int = 100, before_seq: int | None = None) -> list[WalEntry]:
        """Latest row of each request, newest first; ``before_seq`` pages backwards."""
        if type(limit) is not int or (before_seq is not None and type(before_seq) is not int):
            raise LedgerError() from None
        bound = 2**62 if before_seq is None else before_seq
        with self._read() as conn:
            rows = conn.execute(
                f"SELECT e.* FROM wal_entries e WHERE e.seq_no < ? AND {_LATEST} "
                f"ORDER BY e.seq_no DESC LIMIT ?",
                (bound, max(1, min(limit, 500))),
            ).fetchall()
            return [self._row_to_entry(row) for row in rows]

    def committed_r2_entries(self, tx_id: str) -> list[WalEntry]:
        """Latest committed, snapshot-backed R2 row of every request in a transaction."""
        if type(tx_id) is not str or not tx_id:
            raise LedgerError() from None
        with self._read() as conn:
            rows = conn.execute(
                f"SELECT e.* FROM wal_entries e WHERE e.tx_id = ? AND e.status = 'COMMITTED' "
                f"AND e.reversibility_class = 'R2' AND e.pre_snapshot_ref IS NOT NULL "
                f"AND {_LATEST} ORDER BY e.seq_no",
                (tx_id,),
            ).fetchall()
            return [self._row_to_entry(row) for row in rows]

    def check_post_commit_duplicate(self, semantic_dedup_key: str) -> WalEntry | None:
        """Check for post-commit duplicate by semantic dedup key.

        Args:
            semantic_dedup_key: Semantic deduplication key

        Returns:
            Committed WalEntry if duplicate found, None otherwise
        """
        with closing(get_connection(self._db_path)) as conn:
            cursor = conn.execute(
                """
                SELECT * FROM wal_entries
                WHERE semantic_dedup_key = ? AND status = 'COMMITTED'
                ORDER BY seq_no DESC
                LIMIT 1
                """,
                (semantic_dedup_key,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return self._row_to_entry(row)

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with self._read(write=True) as conn:
            yield conn

    def append_transition(self, draft: dict[str, Any]) -> WalEntry:
        """Append a signed event and validate its receipt before committing."""
        try:
            if (
                "execution_json" in draft
                or "request_entry_id" in draft
                or WalStatus(draft["status"]) in (WalStatus.RESERVED, WalStatus.APPROVED)
            ):
                raise LedgerError() from None
            with self._write() as conn:
                return self._append(conn, draft)
        except (KeyError, ValueError, TypeError, sqlite3.Error):
            raise LedgerError() from None

    def _append(self, conn: sqlite3.Connection, draft: dict[str, Any]) -> WalEntry:
        tail = conn.execute("SELECT * FROM wal_entries ORDER BY seq_no DESC LIMIT 1").fetchone()
        if tail and (
            compute_entry_hash(dict(tail)) != tail["entry_hash"]
            or not verify_signature(tail["entry_hash"], tail["entry_signature"])
        ):
            raise LedgerError() from None
        request_id = draft["jsonrpc_req_id"]
        if type(request_id) not in (str, int):
            raise LedgerError() from None
        now = time()
        row = {
            "seq_no": tail["seq_no"] + 1 if tail else 1,
            "entry_id": draft.get("entry_id", uuid4().hex),
            "request_entry_id": draft.get("request_entry_id"),
            "session_id": draft["session_id"],
            "tx_id": draft["tx_id"],
            "jsonrpc_req_id": _encode_request_id(request_id),
            "traceparent": draft["traceparent"],
            "semantic_dedup_key": draft.get("semantic_dedup_key"),
            "tool_id": draft["tool_id"],
            "structural_schema_hash": draft["structural_schema_hash"],
            "binding_hash": draft["binding_hash"],
            "reversibility_class": ReversibilityClass(draft["reversibility_class"]).value,
            "sink_class": SinkClass(draft["sink_class"]).value,
            "taint_sources_in": json.dumps(draft.get("taint_sources_in", [])),
            "taint_sources_out": json.dumps(draft.get("taint_sources_out", [])),
            "cloaked_args_json": draft["cloaked_args_json"],
            "cloaked_result_json": draft.get("cloaked_result_json"),
            "hydrated_payload_hash": draft.get("hydrated_payload_hash"),
            "pre_snapshot_ref": draft.get("pre_snapshot_ref"),
            "pre_checksum": draft.get("pre_checksum"),
            "post_checksum": draft.get("post_checksum"),
            "execution_json": draft.get("execution_json"),
            "status": WalStatus(draft["status"]).value,
            "prev_hash": tail["entry_hash"] if tail else "0" * 64,
            "created_at": now,
            "updated_at": now,
        }
        row["entry_hash"] = compute_entry_hash(row)
        row["entry_signature"] = sign_entry(row["entry_hash"], create_key=tail is None)
        columns = ", ".join(row)
        parameters = ", ".join("?" for _ in row)
        persisted = conn.execute(
            f"INSERT INTO wal_entries ({columns}) VALUES ({parameters}) RETURNING *",
            tuple(row.values()),
        ).fetchone()
        return self._row_to_entry(persisted)

    def transition_status(self, entry_id: str, new_status: WalStatus, **fields: Any) -> WalEntry:
        """Append the next allowed event from the current receipt."""
        try:
            with self._write() as conn:
                row = conn.execute(
                    "SELECT * FROM wal_entries WHERE entry_id = ?", (entry_id,)
                ).fetchone()
                if (
                    row is None
                    or row["execution_json"] is not None
                    or new_status in (WalStatus.RESERVED, WalStatus.APPROVED)
                    or fields.keys() - {"cloaked_result_json", "post_checksum"}
                    or conn.execute(
                        "SELECT 1 FROM wal_entries WHERE request_entry_id = ? AND seq_no > ?",
                        (row["request_entry_id"] or entry_id, row["seq_no"]),
                    ).fetchone()
                ):
                    raise LedgerError() from None
                return self._transition(conn, row, new_status, fields)
        except (ValueError, TypeError, sqlite3.Error):
            raise LedgerError() from None

    def _transition(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        target: WalStatus,
        fields: dict[str, Any],
        *,
        same_status: bool = False,
    ) -> WalEntry:
        previous = WalStatus(row["status"])
        if not (same_status and target is previous) and target not in _TRANSITIONS.get(
            previous, ()
        ):
            raise LedgerError() from None
        draft = dict(row)
        draft.update(fields)
        draft.update(
            entry_id=uuid4().hex,
            request_entry_id=row["request_entry_id"] or row["entry_id"],
            jsonrpc_req_id=_decode_request_id(row["jsonrpc_req_id"]),
            taint_sources_in=json.loads(row["taint_sources_in"]),
            taint_sources_out=json.loads(row["taint_sources_out"]),
            status=target,
        )
        return self._append(conn, draft)

    def recover_on_startup(self) -> list[WalEntry]:
        """Recover active rows without recreating an authorization or resending a call."""
        with self._write() as conn:
            expired = self._expire(conn)
            rows = conn.execute(
                f"""
                SELECT e.* FROM wal_entries e
                WHERE (e.status IN ('RESERVED','DISPATCHED') OR (
                    e.status = 'AWAITING_APPROVAL' AND e.execution_json IS NULL AND EXISTS (
                        SELECT 1 FROM approvals a WHERE a.entry_id = e.entry_id AND a.expires_at <= ?
                    )
                )) AND {_LATEST}
                ORDER BY e.seq_no
                """,
                (self._now().timestamp(),),
            ).fetchall()
            return [
                *expired,
                *(
                    self._transition(
                        conn,
                        row,
                        WalStatus.UNCERTAIN
                        if row["status"] == WalStatus.DISPATCHED
                        else WalStatus.DENIED,
                        {},
                    )
                    for row in rows
                ),
            ]

    def verify_chain(self) -> tuple[bool, str | None]:
        """Verify complete ledger hash chain and signatures.

        Returns:
            Tuple of (is_valid, error_message)
        """
        with closing(get_connection(self._db_path)) as conn:
            cursor = conn.execute("SELECT * FROM wal_entries ORDER BY seq_no")
            entries = [dict(row) for row in cursor.fetchall()]

        return _verify_chain(entries)

    def tail(self) -> tuple[int, str] | None:
        """Sequence number and hash of the newest entry, or ``None`` for an empty ledger."""
        with self._read() as conn:
            row = conn.execute(
                "SELECT seq_no, entry_hash FROM wal_entries ORDER BY seq_no DESC LIMIT 1"
            ).fetchone()
        return None if row is None else (int(row["seq_no"]), str(row["entry_hash"]))

    def entry_hash_at(self, seq_no: int) -> str | None:
        """Hash of the entry at a sequence number, or ``None`` if the ledger has none there."""
        with self._read() as conn:
            row = conn.execute(
                "SELECT entry_hash FROM wal_entries WHERE seq_no = ?", (seq_no,)
            ).fetchone()
        return None if row is None else str(row["entry_hash"])

    def get_trusted_contacts(self) -> frozenset[str]:
        """Retrieve user-promoted trusted contact addresses.

        Returns:
            Frozen set of trusted contact identifiers
        """
        with closing(get_connection(self._db_path)) as conn:
            cursor = conn.execute("SELECT address FROM trusted_contacts")
            return frozenset(row["address"] for row in cursor.fetchall())

    def promote_trusted_contact(self, address: str, approver: str) -> None:
        """Promote contact to trusted status (user action only).

        Args:
            address: Contact address to promote
            approver: User identity performing promotion

        Raises:
            LedgerError: If address is invalid or already trusted
        """
        try:
            if not _valid_text(address) or not _valid_text(approver):
                raise LedgerError() from None
            with self._write() as conn:
                conn.execute(
                    """
                    INSERT INTO trusted_contacts (address, promoted_by)
                    VALUES (?, ?) ON CONFLICT(address) DO NOTHING
                    """,
                    (address, approver),
                )
        except sqlite3.Error:
            raise LedgerError() from None

    def _row_to_entry(self, row: sqlite3.Row) -> WalEntry:
        """Convert SQLite row to WalEntry."""
        return WalEntry(
            seq_no=row["seq_no"],
            entry_id=row["entry_id"],
            session_id=row["session_id"],
            tx_id=row["tx_id"],
            jsonrpc_req_id=_decode_request_id(row["jsonrpc_req_id"]),
            traceparent=row["traceparent"],
            semantic_dedup_key=row["semantic_dedup_key"],
            tool_id=row["tool_id"],
            structural_schema_hash=row["structural_schema_hash"],
            binding_hash=row["binding_hash"],
            reversibility_class=ReversibilityClass(row["reversibility_class"]),
            sink_class=SinkClass(row["sink_class"]),
            taint_sources_in=tuple(json.loads(row["taint_sources_in"])),
            taint_sources_out=tuple(json.loads(row["taint_sources_out"])),
            cloaked_args_json=row["cloaked_args_json"],
            cloaked_result_json=row["cloaked_result_json"],
            hydrated_payload_hash=row["hydrated_payload_hash"],
            pre_snapshot_ref=row["pre_snapshot_ref"],
            pre_checksum=row["pre_checksum"],
            post_checksum=row["post_checksum"],
            status=WalStatus(row["status"]),
            prev_hash=row["prev_hash"],
            entry_hash=row["entry_hash"],
            entry_signature=row["entry_signature"],
        )
