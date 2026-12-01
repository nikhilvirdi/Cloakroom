"""Unit tests for append-only signed WAL ledger."""

from __future__ import annotations

import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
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


@pytest.fixture
def temp_ledger(tmp_path: Path) -> LedgerStore:
    return LedgerStore(tmp_path / "ledger.db")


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
