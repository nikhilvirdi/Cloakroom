"""Ledger queries the pipeline relies on: per-transaction undo history and row-id compensation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloakroom.errors import LedgerError
from cloakroom.ledger import LedgerStore, signing
from cloakroom.ports import (
    ApprovalChallenge,
    ApprovalDecision,
    CanonicalPayload,
    DispatchOutcome,
    DispatchRequest,
    PolicyAction,
    PreparedCall,
    ReversibilityClass,
    SinkClass,
    SnapshotReceipt,
    ToolRequest,
    WalEntry,
    WalStatus,
)


@pytest.fixture(autouse=True)
def _isolated_signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(signing, "_SIGNING_KEY", Ed25519PrivateKey.generate())


def _ledger(path: Path) -> LedgerStore:
    return LedgerStore(path, verify_snapshot_receipt=lambda call, proof: True)


def _request(
    number: int,
    *,
    tx: str = "tx-1",
    session: str = "session-1",
    effect: ReversibilityClass = ReversibilityClass.R2,
) -> ToolRequest:
    return ToolRequest(
        session,
        number,
        tx,
        "documents",
        "write_note",
        "a" * 64,
        "b" * 64,
        effect,
        SinkClass.LOCAL_CLOSED,
        CanonicalPayload({"filename": f"n{number}.txt"}),
    )


def _commit(
    ledger: LedgerStore,
    request: ToolRequest,
    *,
    outcome: Literal[WalStatus.COMMITTED, WalStatus.FAILED] = WalStatus.COMMITTED,
) -> WalEntry:
    """Drive one request through the real ledger to a terminal outcome."""
    reserved = ledger.reserve_request(request)
    call = PreparedCall(
        reserved.entry_id,
        request,
        ("vault", 1),
        request.cloaked_args.sha256,
        PolicyAction.ALLOW,
    )
    ledger.record_prepared(call)
    receipt = None
    if request.reversibility_class is ReversibilityClass.R2:
        ledger.authorize_snapshot(call)
        receipt = SnapshotReceipt(
            f"{request.request_id:064x}", "c" * 64, "fs", call.entry_id, call.hydrated_payload_hash
        )
    ledger.authorize_dispatch(DispatchRequest(call, receipt))
    post = "d" * 64 if outcome is WalStatus.COMMITTED and receipt is not None else None
    return ledger.record_outcome(DispatchOutcome(reserved.entry_id, outcome, post))


def test_committed_r2_history_is_per_transaction_ordered_and_latest_row_only(
    tmp_path: Path,
) -> None:
    ledger = _ledger(tmp_path / "ledger.db")
    first = _commit(ledger, _request(1))
    second = _commit(ledger, _request(2))
    _commit(ledger, _request(3, tx="tx-other"))
    _commit(ledger, _request(4, effect=ReversibilityClass.R0))
    _commit(ledger, _request(5), outcome=WalStatus.FAILED)

    history = ledger.committed_r2_entries("tx-1")

    assert [entry.entry_id for entry in history] == [first.entry_id, second.entry_id]
    assert all(entry.status is WalStatus.COMMITTED for entry in history)
    assert all(entry.session_id == "session-1" for entry in history)
    assert [entry.seq_no for entry in history] == sorted(entry.seq_no for entry in history)
    assert ledger.committed_r2_entries("tx-other")[0].tx_id == "tx-other"
    assert ledger.committed_r2_entries("tx-missing") == []
    for bad in ("", 5, None):
        with pytest.raises(LedgerError):
            ledger.committed_r2_entries(bad)  # type: ignore[arg-type]


def test_history_survives_reopening_the_ledger(tmp_path: Path) -> None:
    path = tmp_path / "ledger.db"
    committed = _commit(_ledger(path), _request(1))
    restarted = _ledger(path).committed_r2_entries("tx-1")
    assert [entry.entry_id for entry in restarted] == [committed.entry_id]
    assert restarted[0].pre_snapshot_ref is not None and restarted[0].post_checksum == "d" * 64


def test_compensation_accepts_row_id_or_request_id_and_leaves_history(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path / "ledger.db")
    by_row = _commit(ledger, _request(1))
    by_request = _commit(ledger, _request(2))

    done = ledger.record_compensation(by_row.entry_id, WalStatus.COMPENSATED)
    assert done.status is WalStatus.COMPENSATED
    assert [entry.entry_id for entry in ledger.committed_r2_entries("tx-1")] == [
        by_request.entry_id
    ]
    with pytest.raises(LedgerError):
        ledger.record_compensation(by_row.entry_id, WalStatus.COMPENSATED)  # already compensated
    with pytest.raises(LedgerError):
        ledger.record_compensation("f" * 32, WalStatus.COMPENSATED)  # unknown id
    with pytest.raises(LedgerError):
        ledger.record_compensation(by_request.entry_id, WalStatus.COMMITTED)  # type: ignore[arg-type]
    assert ledger.verify_chain() == (True, None)


def test_compensation_by_the_original_request_id_still_works(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path / "ledger.db")
    request = _request(1)
    reserved = ledger.reserve_request(request)
    call = PreparedCall(
        reserved.entry_id, request, ("vault", 1), request.cloaked_args.sha256, PolicyAction.ALLOW
    )
    ledger.record_prepared(call)
    ledger.authorize_snapshot(call)
    receipt = SnapshotReceipt("e" * 64, "c" * 64, "fs", call.entry_id, call.hydrated_payload_hash)
    ledger.authorize_dispatch(DispatchRequest(call, receipt))
    ledger.record_outcome(DispatchOutcome(reserved.entry_id, WalStatus.COMMITTED, "d" * 64))
    assert (
        ledger.record_compensation(reserved.entry_id, WalStatus.COMPENSATED).status
        is WalStatus.COMPENSATED
    )
    assert ledger.committed_r2_entries("tx-1") == []


# -- get_entry and open_approvals ------------------------------------------------------------------


def test_get_entry_finds_a_request_by_request_id_or_any_row_id(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path / "ledger.db")
    committed = _commit(ledger, _request(1))
    by_row = ledger.get_entry(committed.entry_id)
    assert by_row is not None and by_row.status is WalStatus.COMMITTED
    assert ledger.get_entry("f" * 32) is None
    for bad in ("", None, 7):
        with pytest.raises(LedgerError):
            ledger.get_entry(bad)  # type: ignore[arg-type]


def _awaiting(ledger: LedgerStore, number: int, expires: datetime) -> ApprovalChallenge:
    request = _request(number, effect=ReversibilityClass.R4)
    reserved = ledger.reserve_request(request)
    call = PreparedCall(
        reserved.entry_id,
        request,
        ("vault", 7),
        request.cloaked_args.sha256,
        PolicyAction.REQUIRE_APPROVAL,
    )
    challenge = ApprovalChallenge(call, expires)
    ledger.request_approval(challenge)
    return challenge


def test_open_approvals_rebuilds_pending_and_approved_calls_after_a_restart(
    tmp_path: Path,
) -> None:
    path = tmp_path / "ledger.db"
    now = datetime.now(UTC)
    first = _ledger(path)
    waiting = _awaiting(first, 1, now + timedelta(minutes=5))
    approved = _awaiting(first, 2, now + timedelta(minutes=5))
    first.resolve_approval(
        ApprovalDecision(
            approved.call.entry_id, approved.call.hydrated_payload_hash, "local_user", True
        )
    )
    denied = _awaiting(first, 3, now + timedelta(minutes=5))
    first.resolve_approval(
        ApprovalDecision(
            denied.call.entry_id, denied.call.hydrated_payload_hash, "local_user", False
        )
    )
    _awaiting(first, 4, now + timedelta(seconds=1))  # expires shortly; filtered by time below
    _commit(first, _request(5))  # unrelated committed work is not an approval

    restarted = _ledger(path)
    rebuilt = {c.call.entry_id: c for c in restarted.open_approvals() if c.expires_at > now}
    assert set(rebuilt) >= {waiting.call.entry_id, approved.call.entry_id}
    assert denied.call.entry_id not in rebuilt
    again = rebuilt[waiting.call.entry_id]
    # Everything the ledger signed is reproduced exactly, so the original call can proceed.
    assert again.call == waiting.call and again.expires_at == waiting.expires_at
    assert again.call.request.cloaked_args == waiting.call.request.cloaked_args
    assert restarted.verify_chain() == (True, None)


def test_open_approvals_omits_expired_ones(tmp_path: Path) -> None:
    class Clock:
        now = datetime.now(UTC)

        def __call__(self) -> datetime:
            return self.now

    clock = Clock()
    ledger = LedgerStore(tmp_path / "ledger.db", clock=clock)
    challenge = _awaiting(ledger, 1, clock.now + timedelta(minutes=1))
    assert [c.call.entry_id for c in ledger.open_approvals()] == [challenge.call.entry_id]
    clock.now += timedelta(minutes=1)
    assert ledger.open_approvals() == ()


def test_recent_entries_pages_newest_first_with_one_row_per_request(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path / "ledger.db")
    entries = [_commit(ledger, _request(n)) for n in range(1, 6)]
    ledger.record_compensation(entries[0].entry_id, WalStatus.COMPENSATED)

    page = ledger.recent_entries(limit=3)
    assert [e.seq_no for e in page] == sorted((e.seq_no for e in page), reverse=True)
    assert len(page) == 3 and len({e.tool_id + str(e.jsonrpc_req_id) for e in page}) == 3

    older = ledger.recent_entries(limit=10, before_seq=page[-1].seq_no)
    seen = [e.seq_no for e in page + older]
    assert len(seen) == len(set(seen)) == 5, "paging neither repeats nor skips a request"
    assert {e.status for e in page + older} == {WalStatus.COMMITTED, WalStatus.COMPENSATED}
    assert len(ledger.recent_entries(limit=0)) == 1 and len(ledger.recent_entries(limit=10**6)) == 5
    for bad in ("5", 1.5, None):
        with pytest.raises(LedgerError):
            ledger.recent_entries(limit=bad)  # type: ignore[arg-type]
    with pytest.raises(LedgerError):
        ledger.recent_entries(before_seq="x")  # type: ignore[arg-type]
