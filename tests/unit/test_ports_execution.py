"""Contract checks for canonical requests, local review, and dispatch."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from threading import Barrier, Lock
from typing import cast
from unittest.mock import Mock

import pytest

from cloakroom.contracts import ApprovalBinding, ApprovalRequest, EffectClass
from cloakroom.errors import DispatcherError, LedgerError, PolicyError, SnapshotError, VaultError
from cloakroom.ports import (
    ApprovalChallenge,
    ApprovalDecision,
    CanonicalPayload,
    DispatchAuthorization,
    DispatchOutcome,
    DispatchRequest,
    HydratedPreview,
    LedgerPort,
    PolicyAction,
    PreparedCall,
    RequestId,
    ReservationResult,
    ReservationStatus,
    ReversibilityClass,
    SinkClass,
    SnapshotAuthorization,
    SnapshotReceipt,
    SnapshotTarget,
    ToolRequest,
    VaultAllocationPlan,
    WalStatus,
)
from cloakroom.vault import _keychain, storage
from cloakroom.vault.engine import VaultEngine
from cloakroom.vault.storage import VaultStorage


def request(
    request_id: RequestId = 7,
    *,
    reversibility_class: ReversibilityClass = ReversibilityClass.R4,
) -> ToolRequest:
    return ToolRequest(
        "session",
        request_id,
        "transaction",
        "server",
        "update",
        "a" * 64,
        "b" * 64,
        reversibility_class,
        SinkClass.LOCAL_CLOSED,
        CanonicalPayload(b'{"arg":"[PERSON_1]"}'),
    )


def prepared(
    payload: CanonicalPayload, *, entry_id: str = "entry", tool_request: ToolRequest | None = None
) -> PreparedCall:
    return PreparedCall(
        entry_id,
        tool_request or request(),
        ("generation", 3),
        payload.sha256,
        PolicyAction.REQUIRE_APPROVAL,
    )


def test_canonical_payload_freezes_nested_input_and_preserves_numeric_spelling() -> None:
    source = {"z": [1, {"value": 2}]}
    payload = CanonicalPayload(source)
    source["z"][1] = {"value": 9}
    assert payload.as_bytes() == b'{"z":[1,{"value":2}]}'

    exact = CanonicalPayload(b'{ "z":[9007199254740993,1.2300000000000000001e-40,-0],"a":true }')
    assert exact.as_bytes() == b'{"a":true,"z":[9007199254740993,1.2300000000000000001e-40,-0]}'
    assert exact == CanonicalPayload(exact.as_bytes())
    assert CanonicalPayload(b'{"value":1}') != CanonicalPayload(b'{"value":1.0}')


@pytest.mark.parametrize(
    "raw",
    [
        b'{"x":1,"x":2}',
        b'{"x":NaN}',
        rb'{"x":"\ud800"}',
        b"[]",
        b'{"x":"\xff"}',
        b'{"x":' + b"[" * 65 + b"0" + b"]" * 65 + b"}",
        {"x": 0.1},
    ],
)
def test_canonical_payload_rejects_invalid_or_lossy_input(raw: object) -> None:
    with pytest.raises(PolicyError):
        CanonicalPayload(raw)


def test_request_keys_distinguish_id_types_and_keep_repeat_identity() -> None:
    integer = request(7)
    string = request("7")
    assert integer.transport_key != string.transport_key
    assert integer.semantic_key == string.semantic_key
    assert integer.semantic_key != replace(integer, tx_id="another").semantic_key
    assert integer.semantic_key != replace(integer, server_id="another").semantic_key
    assert request("").request_id == ""
    for bad_id in (True, 7.0, None, "\ud800"):
        with pytest.raises(LedgerError):
            request(cast(RequestId, bad_id))


def test_preview_and_target_expose_only_explicit_local_projections() -> None:
    arguments = CanonicalPayload(b'{"target":"private-locator","value":8}')
    call = prepared(arguments, tool_request=request(reversibility_class=ReversibilityClass.R2))
    authorization = SnapshotAuthorization(call)
    target = SnapshotTarget(authorization, "fs", "private-locator")
    preview = HydratedPreview(arguments.sha256, arguments.as_bytes().decode())
    assert "private-locator" not in repr((target, preview, arguments))
    assert target.locator_for_snapshot() == "private-locator"
    assert preview.hydrated_payload_hash == call.hydrated_payload_hash

    @dataclass
    class ReviewState:
        review: HydratedPreview

    with pytest.raises(TypeError):
        asdict(ReviewState(preview))
    with pytest.raises(SnapshotError):
        SnapshotTarget(authorization, "fs", "invalid\0locator")
    with pytest.raises(LedgerError):
        SnapshotAuthorization(prepared(arguments))


def test_dispatch_requires_a_matching_snapshot_for_r2() -> None:
    call = prepared(
        CanonicalPayload(b"{}"), tool_request=request(reversibility_class=ReversibilityClass.R2)
    )
    receipt = SnapshotReceipt("snapshot", "c" * 64, "fs", call.entry_id, call.hydrated_payload_hash)
    assert DispatchRequest(call, receipt).snapshot == receipt
    for invalid in (
        None,
        replace(receipt, entry_id="another"),
        replace(receipt, hydrated_payload_hash="d" * 64),
        replace(receipt, pre_checksum="invalid"),
    ):
        with pytest.raises(LedgerError):
            DispatchRequest(call, invalid)
    with pytest.raises(VaultError):
        replace(prepared(CanonicalPayload(b"{}")), policy_action=PolicyAction.ALLOW)
    with pytest.raises(VaultError):
        replace(call, vault_revision=("generation", -1))
    with pytest.raises(LedgerError):
        DispatchOutcome(call.entry_id, WalStatus.UNCERTAIN, "c" * 64)


def test_final_handoff_rejects_changed_bytes_and_consumes_once_concurrently() -> None:
    payload = CanonicalPayload(b'{"amount":0.10000000000000000001}')
    authorization = DispatchAuthorization(DispatchRequest(prepared(payload)))
    with pytest.raises(DispatcherError):
        authorization.arguments_for_handoff(CanonicalPayload(b'{"amount":0.1}'))

    start = Barrier(8)

    def attempt() -> bytes | None:
        start.wait(timeout=10)
        try:
            return authorization.arguments_for_handoff(payload)
        except DispatcherError:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: attempt(), range(8)))
    assert results.count(payload.as_bytes()) == 1
    assert results.count(None) == 7


def test_existing_private_approval_accepts_the_same_canonical_bytes() -> None:
    payload = CanonicalPayload(b'{"amount":3.50}')
    binding = ApprovalBinding(
        approval_id="review",
        host_scope_id="session",
        vault_profile_id="vault",
        vault_generation_id="generation",
        effect=EffectClass.EXTERNAL,
        policy_revision_id="policy",
        execution_revision_id="pin",
        server_identity="server",
        connection_epoch_id="connection",
        tool_name="update",
        input_schema_digest=b"s" * 32,
        process_epoch_id="process",
        expires_at_ns=100,
    )
    approval = ApprovalRequest(
        binding=binding,
        restored_arguments=payload.as_bytes(),
        cloaked_arguments=b"{}",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    grant = approval.approve(approval.payload_hash, current_binding=binding, now_ns=20)
    assert (
        grant.arguments_for_handoff(payload.as_bytes(), current_binding=binding, now_ns=21)
        == payload.as_bytes()
    )


def test_approval_challenge_checks_exact_digest_entry_and_deadline() -> None:
    call = prepared(CanonicalPayload(b"{}"))
    deadline = datetime(2026, 1, 1, tzinfo=UTC)
    challenge = ApprovalChallenge(call, deadline)
    decision = ApprovalDecision(call.entry_id, call.hydrated_payload_hash, "local-user", True)
    assert challenge.matches(decision)
    assert not challenge.matches(
        ApprovalDecision("another", call.hydrated_payload_hash, decision.approver, True)
    )
    assert not challenge.matches(ApprovalDecision(call.entry_id, "d" * 64, decision.approver, True))
    assert not challenge.is_expired(deadline - timedelta(microseconds=1))
    assert challenge.is_expired(deadline)
    with pytest.raises(LedgerError):
        challenge.is_expired(deadline.replace(tzinfo=None))


def test_reservation_contract_under_contention() -> None:
    # Exercise the port's caller-visible outcomes with a test-only atomic adapter.
    # Durable process-safe reservation must be verified against the actual ledger.
    lock = Lock()
    entry_ids = count()
    reservations: dict[tuple[str, RequestId], tuple[ToolRequest, str]] = {}
    committed: dict[tuple[str, str, str, str, CanonicalPayload], str] = {}

    def reserve(candidate: ToolRequest) -> ReservationResult:
        with lock:
            if candidate.reversibility_class in (ReversibilityClass.R0, ReversibilityClass.R1):
                return ReservationResult(ReservationStatus.RESERVED, str(next(entry_ids)))
            existing = reservations.get(candidate.transport_key)
            if existing is not None:
                stored, entry_id = existing
                if stored != candidate:
                    raise LedgerError()
                return ReservationResult(ReservationStatus.EXISTING, entry_id)
            duplicate = committed.get(candidate.semantic_key)
            if duplicate is not None:
                return ReservationResult(ReservationStatus.DUPLICATE, duplicate)
            entry_id = str(next(entry_ids))
            reservations[candidate.transport_key] = candidate, entry_id
            return ReservationResult(ReservationStatus.RESERVED, entry_id)

    adapter = Mock(spec=LedgerPort)
    adapter.reserve_request.side_effect = reserve
    ledger = cast(LedgerPort, adapter)
    start = Barrier(8)

    def retry(_: int) -> ReservationResult:
        start.wait(timeout=10)
        return ledger.reserve_request(request())

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(retry, range(8)))
    assert sum(result.status is ReservationStatus.RESERVED for result in results) == 1
    assert all(result.entry_id == "0" for result in results)
    with pytest.raises(LedgerError):
        ledger.reserve_request(replace(request(), cloaked_args=CanonicalPayload(b"{}")))
    committed[request().semantic_key] = "0"
    assert ledger.reserve_request(request("7")) == ReservationResult(
        ReservationStatus.DUPLICATE, "0"
    )
    read = request(reversibility_class=ReversibilityClass.R0)
    reads = [ledger.reserve_request(read) for _ in range(2)]
    assert all(result.status is ReservationStatus.RESERVED for result in reads)
    assert reads[0].entry_id != reads[1].entry_id


def test_existing_vault_planner_predicts_without_writes_and_rejects_stale_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entries: dict[str, str] = {}

    class Keychain:
        def get_password(self, _service: str, username: str) -> str | None:
            return entries.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            entries[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del entries[username]

    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / "private")
    monkeypatch.setattr(_keychain, "_native_backend", Keychain)
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        first = engine.preview_mints(max_entries=10, max_bytes=1000)
        planner: VaultAllocationPlan = first
        source = engine.current_state()
        keychain_before = entries.copy()
        assert planner.source_state == source
        predicted = planner.mint_or_reuse("PERSON", "Synthetic Example")
        assert engine.current_state() == source
        assert entries == keychain_before

        assert engine.mint_or_reuse("PERSON", "Other Example") == predicted
        with pytest.raises(VaultError):
            first.materialize()
        assert engine.current_state() == (source[0], source[1] + 1)

        second = engine.preview_mints(max_entries=10, max_bytes=1000)
        final_token = second.mint_or_reuse("PERSON", "Synthetic Example")
        assert final_token != predicted
        assert second.materialize() == (source[0], source[1] + 2)
        with pytest.raises(VaultError):
            second.materialize()
