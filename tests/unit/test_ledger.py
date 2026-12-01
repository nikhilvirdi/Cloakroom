"""Unit tests for append-only signed WAL ledger."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloakroom.errors import LedgerError
from cloakroom.ledger import LedgerStore, signing
from cloakroom.ledger.signing import sign_entry
from cloakroom.ports import (
    ApprovalChallenge,
    ApprovalDecision,
    CanonicalPayload,
    DispatchOutcome,
    DispatchRequest,
    PolicyAction,
    PreparedCall,
    RequestId,
    ReservationResult,
    ReservationStatus,
    ReversibilityClass,
    SinkClass,
    SnapshotReceipt,
    ToolRequest,
    WalStatus,
)


@pytest.fixture(autouse=True)
def _isolated_signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(signing, "_SIGNING_KEY", Ed25519PrivateKey.generate())


@pytest.fixture(params=[False, True], ids=["per-transaction", "reused-connection"])
def temp_ledger(tmp_path: Path, request: pytest.FixtureRequest) -> Iterator[LedgerStore]:
    """Every ledger behaviour is exercised both ways: one connection per transaction (the
    default) and one reused connection (what the daemon uses)."""
    store = LedgerStore(tmp_path / "ledger.db", reuse_connection=request.param)
    try:
        yield store
    finally:
        store.close()


def _make_draft(
    session_id: str = "test-session",
    r_class: str = "R2",
    status: str = "AWAITING_APPROVAL",
) -> dict[str, Any]:
    """Create a minimal valid entry draft."""
    return {
        "session_id": session_id,
        "tx_id": uuid4().hex,
        "jsonrpc_req_id": str(uuid4()),
        "traceparent": "00-" + uuid4().hex + "-" + uuid4().hex[:16] + "-01",
        "tool_id": "test_server.test_tool",
        "structural_schema_hash": "a" * 64,
        "binding_hash": "b" * 64,
        "reversibility_class": r_class,
        "sink_class": "LOCAL_CLOSED",
        "cloaked_args_json": "{}",
        "status": status,
    }


class TestLedgerSchema:
    """Test ledger schema and triggers."""

    def test_initialize_creates_tables(self, temp_ledger: LedgerStore) -> None:
        """Schema initialization creates all required tables."""
        with closing(sqlite3.connect(temp_ledger._db_path)) as conn, conn:
            cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
            tables = {row[0] for row in cursor.fetchall()}

        assert "wal_entries" in tables
        assert "transactions" in tables
        assert "approvals" in tables
        assert "trusted_contacts" in tables
        assert "checkpoints" in tables

    def test_trigger_rejects_update(self, temp_ledger: LedgerStore) -> None:
        """Append-only trigger rejects UPDATE on wal_entries."""
        # Insert an entry
        draft = _make_draft(status="COMMITTED")
        entry = temp_ledger.append_transition(draft)

        # Attempt UPDATE directly
        with (
            pytest.raises(sqlite3.IntegrityError, match=r"append-only.*UPDATE"),
            closing(sqlite3.connect(temp_ledger._db_path)) as conn,
            conn,
        ):
            conn.execute(
                "UPDATE wal_entries SET status = 'FAILED' WHERE entry_id = ?",
                (entry.entry_id,),
            )
            conn.commit()

    def test_trigger_rejects_delete(self, temp_ledger: LedgerStore) -> None:
        """Append-only trigger rejects DELETE on wal_entries."""
        # Insert an entry
        draft = _make_draft(status="COMMITTED")
        entry = temp_ledger.append_transition(draft)

        # Attempt DELETE directly
        with (
            pytest.raises(sqlite3.IntegrityError, match=r"append-only.*DELETE"),
            closing(sqlite3.connect(temp_ledger._db_path)) as conn,
            conn,
        ):
            conn.execute("DELETE FROM wal_entries WHERE entry_id = ?", (entry.entry_id,))
            conn.commit()


class TestSigningAndChain:
    """Test signing and chain verification."""

    def test_missing_key_for_existing_ledger_never_reenrolls(
        self, temp_ledger: LedgerStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        temp_ledger.append_transition(_make_draft())
        writes: list[str] = []

        class EmptyKeychain:
            def get_password(self, service: str, username: str) -> str | None:
                return None

            def set_password(self, service: str, username: str, password: str) -> None:
                writes.append(service)

        monkeypatch.setattr(signing, "_SIGNING_KEY", None)
        monkeypatch.setattr(signing, "_get_keychain_backend", EmptyKeychain)

        assert temp_ledger.verify_chain()[0] is False
        with pytest.raises(LedgerError):
            temp_ledger.append_transition(_make_draft())
        assert writes == []
        with closing(sqlite3.connect(temp_ledger._db_path)) as conn:
            assert conn.execute("SELECT count(*) FROM wal_entries").fetchone() == (1,)

    def test_signature_verification(self) -> None:
        """Entry signatures verify correctly."""
        entry_hash = "a" * 64
        signature = sign_entry(entry_hash)

        # Import verify_signature directly
        from cloakroom.ledger.signing import verify_signature

        assert verify_signature(entry_hash, signature) is True

    def test_tampered_hash_fails_verification(self) -> None:
        """Tampered entry hash fails signature verification."""
        entry_hash = "a" * 64
        signature = sign_entry(entry_hash)

        # Tamper with hash
        tampered_hash = "b" * 64

        from cloakroom.ledger.signing import verify_signature

        assert verify_signature(tampered_hash, signature) is False

    @pytest.mark.parametrize("column", ("status", "cloaked_args_json", "hydrated_payload_hash"))
    def test_verify_chain_detects_tampering(self, temp_ledger: LedgerStore, column: str) -> None:
        """Chain verification detects tampered rows."""
        # Insert multiple entries
        for _ in range(3):
            draft = _make_draft()
            temp_ledger.append_transition(draft)

        # Verify chain is initially valid
        is_valid, error = temp_ledger.verify_chain()
        assert is_valid is True
        assert error is None

        # Simulate tampering by directly modifying database
        # (This requires temporarily disabling the trigger)
        with closing(sqlite3.connect(temp_ledger._db_path)) as conn, conn:
            # Drop trigger temporarily
            conn.execute("DROP TRIGGER IF EXISTS reject_wal_entries_update")

            # Tamper with an entry
            value = {
                "status": "FAILED",
                "cloaked_args_json": "[]",
                "hydrated_payload_hash": "a" * 64,
            }
            conn.execute(f"UPDATE wal_entries SET {column} = ? WHERE seq_no = 2", (value[column],))
            conn.commit()

        # Verify chain now fails
        is_valid, error = temp_ledger.verify_chain()
        assert is_valid is False
        assert error is not None and "entry_hash mismatch" in error


class TestInflightRetry:
    """Test in-flight retry detection."""

    def test_r0_bypass_inflight_check(self, temp_ledger: LedgerStore) -> None:
        """R0 tools always return None for in-flight check."""
        draft = _make_draft(r_class="R0")
        draft["jsonrpc_req_id"] = "req-123"
        temp_ledger.append_transition(draft)

        # R0 should always return None
        result = temp_ledger.check_inflight_retry("test-session", "req-123")
        assert result is None

    def test_r2_inflight_reattach(self, temp_ledger: LedgerStore) -> None:
        """R2-R4 tools return existing in-flight entry."""
        draft = _make_draft(r_class="R2", status="DISPATCHED")
        draft["jsonrpc_req_id"] = "req-456"
        entry = temp_ledger.append_transition(draft)

        # Should find the in-flight entry
        result = temp_ledger.check_inflight_retry("test-session", "req-456")
        assert result is not None
        assert result.entry_id == entry.entry_id
        assert result.status == WalStatus.DISPATCHED

    def test_different_session_no_match(self, temp_ledger: LedgerStore) -> None:
        """In-flight check scoped to session."""
        draft = _make_draft(session_id="session-1", r_class="R2")
        draft["jsonrpc_req_id"] = "req-789"
        temp_ledger.append_transition(draft)

        # Different session should not match
        result = temp_ledger.check_inflight_retry("session-2", "req-789")
        assert result is None


class TestPostCommitDuplicate:
    """Test post-commit duplicate detection."""

    def test_duplicate_detection(self, temp_ledger: LedgerStore) -> None:
        """COMMITTED entry with same dedup key is detected."""
        draft = _make_draft(status="COMMITTED")
        draft["semantic_dedup_key"] = "dedup-key-1"
        entry = temp_ledger.append_transition(draft)

        # Check returns the committed entry
        result = temp_ledger.check_post_commit_duplicate("dedup-key-1")
        assert result is not None
        assert result.entry_id == entry.entry_id
        assert result.status == WalStatus.COMMITTED

    def test_no_duplicate_if_not_committed(self, temp_ledger: LedgerStore) -> None:
        """Non-COMMITTED entries don't trigger duplicate detection."""
        draft = _make_draft(status="DISPATCHED")
        draft["semantic_dedup_key"] = "dedup-key-2"
        temp_ledger.append_transition(draft)

        # Should not find duplicate (not COMMITTED)
        result = temp_ledger.check_post_commit_duplicate("dedup-key-2")
        assert result is None

    def test_no_dedup_key_returns_none(self, temp_ledger: LedgerStore) -> None:
        """Missing dedup key returns None."""
        result = temp_ledger.check_post_commit_duplicate("nonexistent-key")
        assert result is None


class TestStatusTransitions:
    """Test status transition operations."""

    def test_transition_status_creates_new_entry(self, temp_ledger: LedgerStore) -> None:
        """Status transition creates new entry (append-only)."""
        draft = _make_draft(status="AWAITING_APPROVAL")
        entry1 = temp_ledger.append_transition(draft)

        # Transition to DISPATCHED
        entry2 = temp_ledger.transition_status(entry1.entry_id, WalStatus.DISPATCHED)

        # New entry created
        assert entry2.entry_id != entry1.entry_id
        assert entry2.status == WalStatus.DISPATCHED
        assert entry2.seq_no > entry1.seq_no

    def test_transition_with_result(self, temp_ledger: LedgerStore) -> None:
        """Status transition can update result fields."""
        draft = _make_draft(status="DISPATCHED")
        entry1 = temp_ledger.append_transition(draft)

        # Transition to COMMITTED with result
        entry2 = temp_ledger.transition_status(
            entry1.entry_id,
            WalStatus.COMMITTED,
            cloaked_result_json='{"result": "success"}',
            post_checksum="checksum123",
        )

        assert entry2.status == WalStatus.COMMITTED
        assert entry2.cloaked_result_json == '{"result": "success"}'
        assert entry2.post_checksum == "checksum123"

    def test_single_use_approval_race(self, temp_ledger: LedgerStore) -> None:
        """Approval state transition race: second approval rejected."""
        draft = _make_draft(status="AWAITING_APPROVAL")
        entry = temp_ledger.append_transition(draft)

        barrier = threading.Barrier(2)

        def attempt() -> bool:
            connection = LedgerStore(temp_ledger._db_path)
            barrier.wait(timeout=5)
            try:
                connection.transition_status(entry.entry_id, WalStatus.DISPATCHED)
            except LedgerError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=2) as pool:
            contenders = [pool.submit(attempt) for _ in range(2)]
            assert sum(result.result(timeout=5) for result in contenders) == 1

    def test_jsonrpc_id_type_is_preserved(self, temp_ledger: LedgerStore) -> None:
        draft = _make_draft()
        request_id = 2**90
        draft["jsonrpc_req_id"] = request_id
        entry = temp_ledger.append_transition(draft)

        assert type(entry.jsonrpc_req_id) is int
        assert entry.jsonrpc_req_id == request_id
        assert temp_ledger.check_inflight_retry(entry.session_id, request_id) == entry
        assert temp_ledger.check_inflight_retry(entry.session_id, str(request_id)) is None


class TestCrashRecovery:
    """Test crash recovery operations."""

    def test_dispatched_to_uncertain(self, temp_ledger: LedgerStore) -> None:
        """DISPATCHED entries transition to UNCERTAIN on recovery."""
        # Create DISPATCHED entry
        draft = _make_draft(status="DISPATCHED")
        entry = temp_ledger.append_transition(draft)

        # Simulate startup recovery
        recovered = temp_ledger.recover_on_startup()

        # Should have recovered one entry
        assert len(recovered) == 1
        assert recovered[0].status == WalStatus.UNCERTAIN

        # Original entry_id is preserved in tx history
        assert recovered[0].tx_id == entry.tx_id

    def test_expired_approval_to_denied(self, temp_ledger: LedgerStore) -> None:
        """Expired AWAITING_APPROVAL entries transition to DENIED."""
        # Create AWAITING_APPROVAL entry with expired approval
        draft = _make_draft(status="AWAITING_APPROVAL")
        entry = temp_ledger.append_transition(draft)

        # Insert expired approval record
        with closing(sqlite3.connect(temp_ledger._db_path)) as conn, conn:
            conn.execute(
                """
                INSERT INTO approvals (approval_id, entry_id, expires_at)
                VALUES (?, ?, ?)
                """,
                (uuid4().hex, entry.entry_id, time.time() - 1),  # Already expired
            )
            conn.commit()

        # Simulate startup recovery
        recovered = temp_ledger.recover_on_startup()

        # Should have recovered one entry
        assert len(recovered) == 1
        assert recovered[0].status == WalStatus.DENIED

    def test_no_auto_retry_on_uncertain(self, temp_ledger: LedgerStore) -> None:
        """UNCERTAIN entries are never auto-retried."""
        draft = _make_draft(status="DISPATCHED")
        temp_ledger.append_transition(draft)

        # Recovery transitions to UNCERTAIN
        recovered = temp_ledger.recover_on_startup()
        assert len(recovered) == 1
        assert recovered[0].status == WalStatus.UNCERTAIN

        # Second recovery should not auto-retry
        recovered2 = temp_ledger.recover_on_startup()
        # UNCERTAIN entries are not in recovery set
        assert len(recovered2) == 0


class TestMonotonicSeqNo:
    """Test monotonic seq_no allocation."""

    def test_concurrent_append_monotonic(self, temp_ledger: LedgerStore) -> None:
        """Concurrent appends produce monotonic seq_no."""
        results = []

        def append_entry() -> None:
            draft = _make_draft()
            entry = temp_ledger.append_transition(draft)
            results.append(entry.seq_no)

        # Launch multiple threads
        threads = [threading.Thread(target=append_entry) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Verify all seq_no are unique and ordered
        assert len(results) == 10
        assert len(set(results)) == 10  # All unique
        assert results == sorted(results)  # Monotonically increasing

    def test_sequential_append_maintains_chain(self, temp_ledger: LedgerStore) -> None:
        """Sequential appends maintain hash chain."""
        entries = []
        for _ in range(5):
            draft = _make_draft()
            entry = temp_ledger.append_transition(draft)
            entries.append(entry)

        # Verify chain links
        assert entries[0].prev_hash == "0" * 64  # Genesis
        for i in range(1, 5):
            assert entries[i].prev_hash == entries[i - 1].entry_hash


class TestTrustedContacts:
    """Test trusted contacts operations."""

    def test_promote_trusted_contact(self, temp_ledger: LedgerStore) -> None:
        """User can promote a contact to trusted."""
        temp_ledger.promote_trusted_contact("alice@example.com", "operator")

        contacts = temp_ledger.get_trusted_contacts()
        assert "alice@example.com" in contacts

    def test_promote_idempotent(self, temp_ledger: LedgerStore) -> None:
        """Promoting same contact twice is idempotent."""
        temp_ledger.promote_trusted_contact("bob@example.com", "operator")
        temp_ledger.promote_trusted_contact("bob@example.com", "operator")

        contacts = temp_ledger.get_trusted_contacts()
        assert "bob@example.com" in contacts

    def test_multiple_trusted_contacts(self, temp_ledger: LedgerStore) -> None:
        """Multiple contacts can be promoted."""
        temp_ledger.promote_trusted_contact("alice@example.com", "operator")
        temp_ledger.promote_trusted_contact("bob@example.com", "operator")
        temp_ledger.promote_trusted_contact("charlie@example.com", "operator")

        contacts = temp_ledger.get_trusted_contacts()
        assert len(contacts) == 3
        assert "alice@example.com" in contacts
        assert "bob@example.com" in contacts
        assert "charlie@example.com" in contacts

    def test_get_trusted_contacts_empty(self, temp_ledger: LedgerStore) -> None:
        """Empty ledger returns empty set."""
        contacts = temp_ledger.get_trusted_contacts()
        assert contacts == frozenset()


class TestChainIntegrity:
    """Test overall chain integrity."""

    def test_signature_chain_after_n_appends(self, temp_ledger: LedgerStore) -> None:
        """Signature chain remains intact after N appends."""
        # Append 20 entries
        for _ in range(20):
            draft = _make_draft()
            temp_ledger.append_transition(draft)

        # Verify complete chain
        is_valid, error = temp_ledger.verify_chain()
        assert is_valid is True
        assert error is None

    def test_empty_ledger_chain_valid(self, temp_ledger: LedgerStore) -> None:
        """Empty ledger has valid (trivial) chain."""
        is_valid, error = temp_ledger.verify_chain()
        assert is_valid is True
        assert error is None


def _typed_request(
    request_id: RequestId = 9,
    *,
    effect: ReversibilityClass = ReversibilityClass.R4,
    nonce: str | None = None,
) -> ToolRequest:
    return ToolRequest(
        "typed-session",
        request_id,
        "typed-tx",
        "documents",
        "write_note",
        "a" * 64,
        "b" * 64,
        effect,
        SinkClass.LOCAL_CLOSED,
        CanonicalPayload(b'{"amount":12.500000000000000001}'),
        nonce,
    )


def _typed_challenge(
    ledger: LedgerStore,
    request: ToolRequest,
    deadline: datetime,
) -> ApprovalChallenge:
    reserved = ledger.reserve_request(request)
    assert reserved.status is ReservationStatus.RESERVED
    call = PreparedCall(
        reserved.entry_id,
        request,
        ("test-generation", 1),
        request.cloaked_args.sha256,
        PolicyAction.REQUIRE_APPROVAL,
    )
    challenge = ApprovalChallenge(call, deadline)
    ledger.request_approval(challenge)
    return challenge


def test_typed_reservation_retry_and_approval_consumption_under_contention(tmp_path: Path) -> None:
    path = tmp_path / "ledger.db"
    ledger = LedgerStore(path)
    req = _typed_request()
    contenders = threading.Barrier(6)

    def reserve(_: int) -> ReservationResult:
        other = LedgerStore(path)
        contenders.wait(10)
        return other.reserve_request(req)

    with ThreadPoolExecutor(max_workers=6) as pool:
        receipts = list(pool.map(reserve, range(6)))
    assert sum(receipt.status is ReservationStatus.RESERVED for receipt in receipts) == 1
    assert len({receipt.entry_id for receipt in receipts}) == 1
    call = PreparedCall(
        receipts[0].entry_id,
        req,
        ("vault-revision", 1),
        req.cloaked_args.sha256,
        PolicyAction.REQUIRE_APPROVAL,
    )
    challenge = ApprovalChallenge(call, datetime.now(UTC) + timedelta(minutes=5))
    ledger.request_approval(challenge)
    with pytest.raises(LedgerError):
        ledger.transition_status(call.entry_id, WalStatus.DISPATCHED)
    with pytest.raises(LedgerError):
        ledger.reserve_request(replace(req, cloaked_args=CanonicalPayload({})))
    wrong = ApprovalDecision(call.entry_id, "0" * 64, "local_user", True)
    with pytest.raises(LedgerError):
        ledger.resolve_approval(wrong)

    decision = ApprovalDecision(call.entry_id, req.cloaked_args.sha256, "local_user", True)
    approval_barrier = threading.Barrier(2)

    def resolve(_: int) -> bool:
        other = LedgerStore(path)
        approval_barrier.wait(10)
        try:
            return other.resolve_approval(decision).status is WalStatus.APPROVED
        except LedgerError:
            return False

    def authorize(_: int) -> bool:
        other = LedgerStore(path)
        approval_barrier.wait(10)
        try:
            handoff = other.authorize_dispatch(DispatchRequest(call))
        except LedgerError:
            return False
        return handoff.arguments_for_handoff(req.cloaked_args) == req.cloaked_args.as_bytes()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(resolve, range(2))) == 1
        assert sum(pool.map(authorize, range(2))) == 1
    committed = ledger.record_outcome(DispatchOutcome(call.entry_id, WalStatus.COMMITTED))
    duplicate = ledger.reserve_request(replace(req, request_id="9"))
    assert duplicate == ReservationResult(ReservationStatus.DUPLICATE, committed.entry_id)
    repeat = replace(req, request_id="9", idempotency_nonce="distinct-repeat")
    assert ledger.reserve_request(repeat).status is ReservationStatus.RESERVED
    assert ledger.check_inflight_retry(repeat.session_id, "9") is not None
    assert ledger.check_inflight_retry(repeat.session_id, 9) is None
    ledger.recover_on_startup()
    with pytest.raises(LedgerError):
        ledger.reserve_request(replace(repeat, request_id=10))
    assert ledger.verify_chain() == (True, None)


@pytest.mark.parametrize("effect", [ReversibilityClass.R0, ReversibilityClass.R1])
def test_non_mutating_port_requests_never_use_dedup(
    temp_ledger: LedgerStore,
    effect: ReversibilityClass,
) -> None:
    request = _typed_request(effect=effect)
    results = [temp_ledger.reserve_request(request) for _ in range(2)]
    assert all(result.status is ReservationStatus.RESERVED for result in results)
    assert results[0].entry_id != results[1].entry_id


def test_approval_expiry_is_inclusive_and_persists_denial(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    ledger = LedgerStore(tmp_path / "ledger.db", clock=lambda: now)
    deadline = now + timedelta(seconds=10)
    req = _typed_request()
    challenge = _typed_challenge(ledger, req, deadline)
    decision = ApprovalDecision(
        challenge.call.entry_id, req.cloaked_args.sha256, "local_user", True
    )
    now = deadline
    assert ledger.resolve_approval(decision).status is WalStatus.DENIED
    with pytest.raises(LedgerError):
        ledger.authorize_dispatch(DispatchRequest(challenge.call))

    deadline = now + timedelta(seconds=10)
    challenge = _typed_challenge(ledger, replace(req, request_id=10), deadline)
    decision = ApprovalDecision(
        challenge.call.entry_id, req.cloaked_args.sha256, "local_user", True
    )
    ledger.resolve_approval(decision)
    now = deadline
    with pytest.raises(LedgerError):
        ledger.authorize_dispatch(DispatchRequest(challenge.call))
    assert ledger.expire_approvals() == ()
    assert ledger.check_inflight_retry(req.session_id, 10) is None
    with closing(sqlite3.connect(ledger._db_path)) as conn:
        assert conn.execute("SELECT status FROM wal_entries ORDER BY seq_no DESC").fetchone() == (
            "DENIED",
        )


def test_r2_dispatch_requires_adapter_verified_snapshot_and_post_checksum(tmp_path: Path) -> None:
    trusted: SnapshotReceipt | None = None
    ledger = LedgerStore(
        tmp_path / "ledger.db",
        verify_snapshot_receipt=lambda call, proof: (
            proof is trusted and call.entry_id == proof.entry_id
        ),
    )
    req = _typed_request(effect=ReversibilityClass.R2)
    reserved = ledger.reserve_request(req)
    call = PreparedCall(
        reserved.entry_id,
        req,
        ("vault-revision", 1),
        req.cloaked_args.sha256,
        PolicyAction.ALLOW,
    )
    with pytest.raises(LedgerError):
        ledger.authorize_snapshot(call)
    ledger.record_prepared(call)
    permission = ledger.authorize_snapshot(call)
    trusted = SnapshotReceipt("opaque", "c" * 64, "fs", call.entry_id, call.hydrated_payload_hash)
    with pytest.raises(LedgerError):
        ledger.authorize_dispatch(
            DispatchRequest(call, replace(trusted, pre_snapshot_ref="foreign"))
        )
    permit = ledger.authorize_dispatch(DispatchRequest(call, trusted))
    assert permit.request.call is permission.call
    with pytest.raises(LedgerError):
        ledger.authorize_snapshot(call)
    with pytest.raises(LedgerError):
        ledger.record_outcome(DispatchOutcome(call.entry_id, WalStatus.COMMITTED))
    committed = ledger.record_outcome(DispatchOutcome(call.entry_id, WalStatus.COMMITTED, "d" * 64))
    assert committed.pre_snapshot_ref == trusted.pre_snapshot_ref
    assert committed.pre_checksum == trusted.pre_checksum
    assert committed.post_checksum == "d" * 64
    with pytest.raises(LedgerError):
        permit.arguments_for_handoff(req.cloaked_args)


def test_legacy_ledger_schema_upgrade_preserves_existing_signed_rows(tmp_path: Path) -> None:
    path = tmp_path / "ledger.db"
    ledger = LedgerStore(path)
    entry = ledger.append_transition(_make_draft(status="COMMITTED"))
    # Recreate the original signed table shape for the migration fixture.
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("DROP TRIGGER reject_wal_entries_update")
        conn.execute("ALTER TABLE wal_entries DROP COLUMN execution_json")
        conn.execute("PRAGMA user_version = 0")
    upgraded = LedgerStore(path)
    assert upgraded.verify_chain() == (True, None)
    with closing(sqlite3.connect(path)) as conn:
        (stored,) = conn.execute("SELECT entry_hash FROM wal_entries").fetchone()
        assert stored == entry.entry_hash
        assert conn.execute("PRAGMA user_version").fetchone() == (1,)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert upgraded.reserve_request(_typed_request()).status is ReservationStatus.RESERVED


class TestReusedConnection:
    """B-08: the daemon keeps one connection; durability and crash behaviour must not change."""

    def test_one_connection_serves_every_transaction(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from cloakroom.ledger import schema as ledger_schema
        from cloakroom.ledger import store as store_module

        opened: list[bool] = []
        real = ledger_schema.get_connection

        def counting(path: Path, **kwargs: Any) -> sqlite3.Connection:
            opened.append(bool(kwargs.get("shared")))
            return real(path, **kwargs)

        monkeypatch.setattr(store_module, "get_connection", counting)
        shared = LedgerStore(tmp_path / "shared.db", reuse_connection=True)
        plain = LedgerStore(tmp_path / "plain.db")
        try:
            opened.clear()
            for _ in range(10):
                shared.append_transition(_make_draft())
                shared.recent_entries(3)
            assert opened == [True], "one shared connection, opened once, for 20 transactions"
            opened.clear()
            for _ in range(5):
                plain.append_transition(_make_draft())
            assert opened == [False] * 5, "the default still opens one per transaction"
        finally:
            shared.close()

    def test_every_commit_keeps_the_durable_settings(self, tmp_path: Path) -> None:
        store = LedgerStore(tmp_path / "ledger.db", reuse_connection=True)
        try:
            store.append_transition(_make_draft(status="DISPATCHED"))
            assert store._shared is not None
            assert store._shared.execute("PRAGMA synchronous").fetchone()[0] == 2  # FULL
            assert store._shared.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        finally:
            store.close()

    def test_close_releases_the_file_and_the_store_still_works_afterwards(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "ledger.db"
        store = LedgerStore(path, reuse_connection=True)
        store.append_transition(_make_draft())
        store.close()
        store.close()  # idempotent
        assert len(store.recent_entries(5)) == 1, "it reopens lazily rather than failing"
        store.close()
        path.unlink()  # a lingering handle would make this fail on Windows
        for sidecar in (path.with_name("ledger.db-wal"), path.with_name("ledger.db-shm")):
            assert not sidecar.exists()

    def test_concurrent_threads_share_it_safely(self, tmp_path: Path) -> None:
        store = LedgerStore(tmp_path / "ledger.db", reuse_connection=True)
        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda _: store.append_transition(_make_draft()), range(60)))
            assert store.verify_chain() == (True, None)
            assert len(store.recent_entries(100)) == 60
        finally:
            store.close()

    def test_a_process_killed_with_a_reused_connection_recovers_as_uncertain(
        self, tmp_path: Path
    ) -> None:
        """Parity with the per-transaction store: DISPATCHED survives a hard exit."""
        import subprocess
        import sys

        path = tmp_path / "ledger.db"
        script = (
            "import os, sys, uuid\n"
            "from pathlib import Path\n"
            "from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey\n"
            "from cloakroom.ledger import LedgerStore, signing\n"
            "signing._SIGNING_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))\n"
            "store = LedgerStore(Path(sys.argv[1]), reuse_connection=True)\n"
            "store.append_transition({\n"
            "    'session_id': 's', 'tx_id': uuid.uuid4().hex, 'jsonrpc_req_id': 'r1',\n"
            "    'traceparent': '00-' + uuid.uuid4().hex + '-' + uuid.uuid4().hex[:16] + '-01',\n"
            "    'tool_id': 'a.b', 'structural_schema_hash': 'a' * 64, 'binding_hash': 'b' * 64,\n"
            "    'reversibility_class': 'R2', 'sink_class': 'LOCAL_CLOSED',\n"
            "    'cloaked_args_json': '{}', 'status': 'DISPATCHED'})\n"
            "os._exit(0)  # no close, no handler: the connection is simply gone\n"
        )
        subprocess.run([sys.executable, "-c", script, str(path)], check=True, timeout=60)
        signing._SIGNING_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
        survivor = LedgerStore(path)
        recovered = survivor.recover_on_startup()
        assert [entry.status for entry in recovered] == [WalStatus.UNCERTAIN]
        assert survivor.verify_chain() == (True, None)


class TestOpenAfterHardKill:
    """Right after a hard kill Windows can briefly refuse the first open (disk I/O error)."""

    class _Stub:
        instances: list[TestOpenAfterHardKill._Stub]

        def __init__(self, failures: list[str]) -> None:
            self.failures = failures
            self.closed = False
            self.row_factory: Any = None

        def execute(self, sql: str) -> Any:
            if self.failures:
                raise sqlite3.OperationalError(self.failures.pop(0))
            return self

        def close(self) -> None:
            self.closed = True

    def _install(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scripted: list[list[str]]
    ) -> tuple[Path, list[TestOpenAfterHardKill._Stub]]:
        from cloakroom.ledger import schema as ledger_schema

        path = tmp_path / "ledger.db"
        path.write_bytes(b"")
        made: list[TestOpenAfterHardKill._Stub] = []

        def fake_connect(*_args: Any, **_kwargs: Any) -> TestOpenAfterHardKill._Stub:
            stub = self._Stub(scripted[min(len(made), len(scripted) - 1)])
            made.append(stub)
            return stub

        monkeypatch.setattr("cloakroom.ledger.schema.sqlite3.connect", fake_connect)
        monkeypatch.setattr(ledger_schema, "_OPEN_RETRY_SECONDS", 0.0)
        return path, made

    def test_a_transient_error_is_retried_and_each_failed_attempt_is_closed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from cloakroom.ledger.schema import get_connection

        path, made = self._install(
            monkeypatch, tmp_path, [["disk I/O error"], ["disk I/O error"], []]
        )
        connection = get_connection(path)
        assert cast(Any, connection) is made[-1] and len(made) == 3
        assert [stub.closed for stub in made] == [True, True, False]

    def test_it_gives_up_after_the_limit(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        from cloakroom.ledger import schema as ledger_schema

        path, made = self._install(monkeypatch, tmp_path, [["disk I/O error"] * 50])
        monkeypatch.setattr(ledger_schema, "_OPEN_ATTEMPTS", 5)
        with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
            ledger_schema.get_connection(path)
        assert len(made) == 5 and all(stub.closed for stub in made)

    @pytest.mark.parametrize("message", ["database is locked", "unable to open database file"])
    def test_any_other_error_is_raised_at_once(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, message: str
    ) -> None:
        from cloakroom.ledger.schema import get_connection

        path, made = self._install(monkeypatch, tmp_path, [[message]])
        with pytest.raises(sqlite3.OperationalError, match=message):
            get_connection(path)
        assert len(made) == 1 and made[0].closed


@pytest.mark.asyncio
async def test_the_ledger_profile_shows_where_reuse_saves_time() -> None:
    """The profile that backs B-08's before/after claim: same work, much less setup and commit."""
    import importlib.util
    import sys as _sys

    path = Path(__file__).resolve().parents[2] / "benchmarks" / "eval_transactions_latency.py"
    spec = importlib.util.spec_from_file_location("eval_transactions_latency", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    _sys.modules["eval_transactions_latency"] = module
    spec.loader.exec_module(module)

    profile = await module.measure_ledger_profile(4)
    before, after = profile["per_transaction_connection"], profile["reused_connection"]
    for label in ("R0", "R2", "R4"):
        # The calls do the same ledger work either way...
        assert (
            before[label]["ledger_transactions_per_call"]
            == after[label]["ledger_transactions_per_call"]
        )
        assert before[label]["ledger_writes_per_call"] == after[label]["ledger_writes_per_call"]
        assert after[label]["ledger_writes_per_call"] >= 3
        # ...and the saving is in opening and closing connections, not in the statements.
        overhead_before = before[label]["setup_ms_per_call"] + before[label]["commit_ms_per_call"]
        overhead_after = after[label]["setup_ms_per_call"] + after[label]["commit_ms_per_call"]
        assert overhead_after < overhead_before


class TestCheckpointAnchoring:
    """B-09: signed checkpoints kept outside the ledger catch a swapped or rolled-back ledger."""

    @pytest.fixture
    def target(self, tmp_path: Path) -> Any:
        from cloakroom.ledger.anchoring import FileAnchor

        return FileAnchor(tmp_path / "anchors" / "anchors.jsonl")

    @staticmethod
    def _fill(ledger: LedgerStore, count: int) -> None:
        for _ in range(count):
            ledger.append_transition(_make_draft())

    @staticmethod
    def _rewrite(target: Any, lines: list[str]) -> None:
        target.path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_an_anchor_is_signed_chained_and_only_written_when_the_ledger_moved(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import GENESIS, anchor_ledger

        assert anchor_ledger(temp_ledger, target) is None, "an empty ledger has nothing to anchor"
        self._fill(temp_ledger, 4)
        first = anchor_ledger(temp_ledger, target)
        assert first is not None and first.seq_no == 4 and first.prev == GENESIS
        assert anchor_ledger(temp_ledger, target) is None, "unchanged since the last anchor"
        self._fill(temp_ledger, 2)
        second = anchor_ledger(temp_ledger, target)
        assert second is not None and second.seq_no == 6 and second.prev == first.digest
        assert [a.seq_no for a in target.read()] == [4, 6]

    def test_a_healthy_ledger_verifies_against_its_anchors(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import anchor_ledger, verify_against_anchors

        for _ in range(3):
            self._fill(temp_ledger, 3)
            anchor_ledger(temp_ledger, target)
        report = verify_against_anchors(temp_ledger, target)
        assert report.ok and report.anchors == 3 and report.latest_seq_no == 9
        assert report.problems == ()
        self._fill(temp_ledger, 5)  # growing after the last anchor is normal
        assert verify_against_anchors(temp_ledger, target).ok

    def test_a_ledger_replaced_by_another_valid_one_is_caught(
        self, temp_ledger: LedgerStore, target: Any, tmp_path: Path
    ) -> None:
        from cloakroom.ledger.anchoring import anchor_ledger, verify_against_anchors

        self._fill(temp_ledger, 5)
        anchor_ledger(temp_ledger, target)
        forged = LedgerStore(tmp_path / "forged.db")  # valid chain, signed by the same key
        self._fill(forged, 8)
        assert forged.verify_chain() == (True, None), "the forgery is internally consistent"
        report = verify_against_anchors(forged, target)
        assert not report.ok
        assert any("differs" in problem for problem in report.problems)

    def test_a_ledger_rolled_back_to_an_earlier_point_is_caught(
        self, temp_ledger: LedgerStore, target: Any, tmp_path: Path
    ) -> None:
        from cloakroom.ledger.anchoring import anchor_ledger, verify_against_anchors

        self._fill(temp_ledger, 6)
        anchor_ledger(temp_ledger, target)
        shorter = LedgerStore(tmp_path / "shorter.db")
        self._fill(shorter, 3)
        report = verify_against_anchors(shorter, target)
        assert not report.ok and any("shorter" in problem for problem in report.problems)

    def test_it_refuses_to_anchor_a_ledger_that_does_not_verify(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import AnchorError, anchor_ledger

        self._fill(temp_ledger, 3)
        with closing(sqlite3.connect(temp_ledger._db_path)) as conn, conn:
            conn.execute("DROP TRIGGER IF EXISTS reject_wal_entries_update")
            conn.execute("UPDATE wal_entries SET cloaked_args_json = '{\"x\":1}' WHERE seq_no = 1")
        with pytest.raises(AnchorError) as caught:
            anchor_ledger(temp_ledger, target)
        assert "does not verify" in caught.value.reason and not target.path.exists()

    def test_it_will_not_anchor_a_ledger_that_is_behind_its_latest_anchor(
        self, temp_ledger: LedgerStore, target: Any, tmp_path: Path
    ) -> None:
        from cloakroom.ledger.anchoring import AnchorError, anchor_ledger

        self._fill(temp_ledger, 6)
        anchor_ledger(temp_ledger, target)
        rolled_back = LedgerStore(tmp_path / "rolled.db")
        self._fill(rolled_back, 2)
        with pytest.raises(AnchorError) as caught:
            anchor_ledger(rolled_back, target)
        assert "behind" in caught.value.reason
        assert len(target.read()) == 1, "the rollback was not blessed with a new anchor"

    def _three_anchors(self, ledger: LedgerStore, target: Any) -> list[str]:
        from cloakroom.ledger.anchoring import anchor_ledger

        for _ in range(3):
            self._fill(ledger, 2)
            anchor_ledger(ledger, target)
        lines: list[str] = target.path.read_text(encoding="utf-8").splitlines()
        return lines

    def test_editing_an_anchor_in_the_middle_is_caught(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import verify_against_anchors

        lines = self._three_anchors(temp_ledger, target)
        record = json.loads(lines[1])
        record["seq_no"] = record["seq_no"] - 1
        lines[1] = json.dumps(record, sort_keys=True, separators=(",", ":"))
        self._rewrite(target, lines)
        report = verify_against_anchors(temp_ledger, target)
        assert not report.ok and any("digest" in problem for problem in report.problems)

    def test_deleting_or_reordering_anchors_is_caught(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import verify_against_anchors

        lines = self._three_anchors(temp_ledger, target)
        self._rewrite(target, [lines[0], lines[2]])
        removed = verify_against_anchors(temp_ledger, target)
        assert not removed.ok and any("follow" in problem for problem in removed.problems)
        self._rewrite(target, [lines[1], lines[0], lines[2]])
        assert not verify_against_anchors(temp_ledger, target).ok

    def test_a_forged_signature_or_a_different_key_is_caught(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import verify_against_anchors

        lines = self._three_anchors(temp_ledger, target)
        record = json.loads(lines[0])
        record["signature"] = "00" * 64
        lines[0] = json.dumps(record, sort_keys=True, separators=(",", ":"))
        self._rewrite(target, lines)
        assert any(
            "signature" in problem
            for problem in verify_against_anchors(temp_ledger, target).problems
        )

    def test_anchors_signed_by_another_key_do_not_verify(
        self, temp_ledger: LedgerStore, target: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from cloakroom.ledger.anchoring import verify_against_anchors

        self._three_anchors(temp_ledger, target)
        monkeypatch.setattr(signing, "_SIGNING_KEY", Ed25519PrivateKey.generate())
        report = verify_against_anchors(temp_ledger, target)
        assert not report.ok and any("signature" in problem for problem in report.problems)

    def test_it_will_not_extend_a_broken_anchor_file(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import AnchorError, anchor_ledger

        lines = self._three_anchors(temp_ledger, target)
        self._rewrite(target, [lines[0], lines[2]])
        self._fill(temp_ledger, 2)
        with pytest.raises(AnchorError) as caught:
            anchor_ledger(temp_ledger, target)
        assert "will not be extended" in caught.value.reason

    def test_garbage_in_the_anchor_file_is_reported_not_raised_by_verification(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import verify_against_anchors

        self._fill(temp_ledger, 2)
        target.path.parent.mkdir(parents=True, exist_ok=True)
        target.path.write_text("this is not json\n", encoding="utf-8")
        report = verify_against_anchors(temp_ledger, target)
        assert not report.ok and report.anchors == 0

    def test_removing_the_newest_anchors_cannot_be_seen_from_the_file_alone(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        """A stated limit, pinned: this is why the target should be append-only elsewhere."""
        from cloakroom.ledger.anchoring import verify_against_anchors

        lines = self._three_anchors(temp_ledger, target)
        self._rewrite(target, lines[:2])
        report = verify_against_anchors(temp_ledger, target)
        assert report.ok and report.anchors == 2

    @pytest.mark.asyncio
    async def test_the_periodic_anchorer_checkpoints_and_never_raises(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import PeriodicAnchorer, verify_against_anchors

        self._fill(temp_ledger, 3)
        anchorer = PeriodicAnchorer(temp_ledger, target, 0.05)
        anchorer.start()
        assert anchorer.anchored == 1, "one checkpoint is taken at start"
        self._fill(temp_ledger, 2)
        async with asyncio.timeout(10):
            while anchorer.anchored < 2:
                await asyncio.sleep(0.05)
        self._fill(temp_ledger, 1)
        await anchorer.stop()
        assert anchorer.anchored >= 3, "and a last one on the way out"
        assert verify_against_anchors(temp_ledger, target).ok

        with closing(sqlite3.connect(temp_ledger._db_path)) as conn, conn:
            conn.execute("DROP TRIGGER IF EXISTS reject_wal_entries_update")
            conn.execute("UPDATE wal_entries SET cloaked_args_json = '{\"x\":1}' WHERE seq_no = 1")
        assert anchorer.anchor_once() is None
        assert anchorer.last_error is not None and "does not verify" in anchorer.last_error

    def test_a_non_positive_interval_is_refused(
        self, temp_ledger: LedgerStore, target: Any
    ) -> None:
        from cloakroom.ledger.anchoring import AnchorError, PeriodicAnchorer

        with pytest.raises(AnchorError):
            PeriodicAnchorer(temp_ledger, target, 0)


class TestConcurrentAnchoring:
    """Shutdown cancels the periodic task but not a checkpoint already running in a thread."""

    def test_two_checkpoints_at_once_never_break_the_anchor_chain(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from cloakroom.ledger.anchoring import FileAnchor, PeriodicAnchorer, verify_against_anchors

        ledger = LedgerStore(tmp_path / "ledger.db", reuse_connection=True)
        try:
            for _ in range(3):
                ledger.append_transition(_make_draft())
            target = FileAnchor(tmp_path / "anchors.jsonl")
            real_read = FileAnchor.read
            barrier = threading.Barrier(2, timeout=10)

            def slow_read(self: FileAnchor) -> list[Any]:
                anchors = real_read(self)
                with suppress(threading.BrokenBarrierError):
                    barrier.wait()  # both threads have read the same anchors before either writes
                return anchors

            monkeypatch.setattr(FileAnchor, "read", slow_read)
            anchorer = PeriodicAnchorer(ledger, target, 60)
            threads = [threading.Thread(target=anchorer.anchor_once) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
            monkeypatch.setattr(FileAnchor, "read", real_read)
            report = verify_against_anchors(ledger, target)
            assert report.ok, report.problems
            assert len(target.read()) == 1, "the second checkpoint saw the first and did nothing"
        finally:
            ledger.close()

    def test_a_stale_writer_cannot_append_to_a_moved_on_file(self, tmp_path: Path) -> None:
        """A second process that read the file earlier must not extend a chain that has moved on."""
        from cloakroom.ledger.anchoring import AnchorError, FileAnchor, anchor_ledger

        ledger = LedgerStore(tmp_path / "ledger.db")
        target = FileAnchor(tmp_path / "anchors.jsonl")
        ledger.append_transition(_make_draft())
        stale = anchor_ledger(ledger, target)
        assert stale is not None
        ledger.append_transition(_make_draft())
        anchor_ledger(ledger, target)  # the chain moves on
        with pytest.raises(AnchorError) as caught:
            target.append(stale)  # an old record whose predecessor is no longer the newest
        assert "changed" in caught.value.reason
        assert len(target.read()) == 2
