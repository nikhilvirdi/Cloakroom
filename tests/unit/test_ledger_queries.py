"""Ledger queries the pipeline relies on: per-transaction undo history and row-id compensation."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloakroom.errors import LedgerError
from cloakroom.ledger import LedgerStore, signing
from cloakroom.ports import (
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
