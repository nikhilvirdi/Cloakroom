"""Rebinding an approval to a newer vault revision must never widen what was approved."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloakroom.errors import LedgerError
from cloakroom.ledger import LedgerStore, signing
from cloakroom.ports import (
    ApprovalChallenge,
    ApprovalDecision,
    CanonicalPayload,
    DispatchRequest,
    PolicyAction,
    PreparedCall,
    ReversibilityClass,
    SinkClass,
    ToolRequest,
    WalStatus,
)

NOW = datetime(2030, 1, 1, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _isolated_signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(signing, "_SIGNING_KEY", Ed25519PrivateKey.generate())


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def _request(args: dict[str, str] | None = None) -> ToolRequest:
    return ToolRequest(
        "session",
        1,
        "tx",
        "mail",
        "send",
        "a" * 64,
        "b" * 64,
        ReversibilityClass.R4,
        SinkClass.EXTERNAL_RECIPIENT,
        CanonicalPayload(args or {"body": "hello"}),
    )


def _awaiting(tmp_path: Path) -> tuple[LedgerStore, Clock, ApprovalChallenge]:
    clock = Clock()
    ledger = LedgerStore(tmp_path / "ledger.db", clock=clock)
    request = _request()
    reserved = ledger.reserve_request(request)
    call = PreparedCall(
        reserved.entry_id,
        request,
        ("generation", 5),
        request.cloaked_args.sha256,
        PolicyAction.REQUIRE_APPROVAL,
    )
    challenge = ApprovalChallenge(call, NOW + timedelta(minutes=5))
    ledger.request_approval(challenge)
    return ledger, clock, challenge


def _newer(call: PreparedCall, revision: int = 9) -> PreparedCall:
    return replace(call, vault_revision=(call.vault_revision[0], revision))


def _approve(ledger: LedgerStore, call: PreparedCall) -> None:
    decision = ApprovalDecision(call.entry_id, call.hydrated_payload_hash, "local_user", True)
    assert ledger.resolve_approval(decision).status is WalStatus.APPROVED


def test_rebinding_keeps_the_approval_and_only_the_new_binding_can_dispatch(
    tmp_path: Path,
) -> None:
    ledger, _, challenge = _awaiting(tmp_path)
    old, new = challenge.call, _newer(challenge.call)

    rebound = ledger.rebind_prepared(old, new)
    assert rebound.status is WalStatus.AWAITING_APPROVAL
    _approve(ledger, new)
    with pytest.raises(LedgerError):
        ledger.authorize_dispatch(DispatchRequest(old))  # the stale binding is dead
    assert ledger.authorize_dispatch(DispatchRequest(new)).request.call is new
    assert ledger.verify_chain() == (True, None)


def test_an_already_approved_call_can_be_rebound_and_then_dispatched(tmp_path: Path) -> None:
    ledger, _, challenge = _awaiting(tmp_path)
    _approve(ledger, challenge.call)
    new = _newer(challenge.call)
    assert ledger.rebind_prepared(challenge.call, new).status is WalStatus.APPROVED
    assert ledger.authorize_dispatch(DispatchRequest(new)) is not None


def test_equal_revision_rebind_is_allowed_and_a_second_rebind_chains_from_the_first(
    tmp_path: Path,
) -> None:
    ledger, _, challenge = _awaiting(tmp_path)
    first = _newer(challenge.call, 7)
    ledger.rebind_prepared(challenge.call, first)
    with pytest.raises(LedgerError):
        ledger.rebind_prepared(challenge.call, _newer(challenge.call, 8))  # stale `old`
    second = _newer(challenge.call, 8)
    ledger.rebind_prepared(first, second)
    ledger.rebind_prepared(second, replace(second))  # same revision: a no-op rebind


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda call: replace(call, hydrated_payload_hash="9" * 64), id="other-bytes"),
        pytest.param(
            lambda call: replace(call, vault_revision=("other", 9)), id="other-generation"
        ),
        pytest.param(lambda call: replace(call, vault_revision=("generation", 4)), id="backwards"),
        pytest.param(lambda call: replace(call, entry_id="f" * 32), id="other-entry"),
        pytest.param(
            lambda call: replace(call, request=_request({"body": "different"})), id="other-request"
        ),
    ],
)
def test_any_change_beyond_the_revision_is_refused_and_leaves_the_approval_intact(
    tmp_path: Path, mutate: object
) -> None:
    ledger, _, challenge = _awaiting(tmp_path)
    forged = mutate(_newer(challenge.call))  # type: ignore[operator]
    with pytest.raises(LedgerError):
        ledger.rebind_prepared(challenge.call, forged)
    _approve(ledger, challenge.call)  # the original binding still works
    assert ledger.authorize_dispatch(DispatchRequest(challenge.call)) is not None


def test_non_calls_are_refused(tmp_path: Path) -> None:
    ledger, _, challenge = _awaiting(tmp_path)
    for old, new in ((None, challenge.call), (challenge.call, None), ("x", "y")):
        with pytest.raises(LedgerError):
            ledger.rebind_prepared(old, new)  # type: ignore[arg-type]


def test_expired_denied_dispatched_or_unprepared_calls_cannot_be_rebound(tmp_path: Path) -> None:
    ledger, clock, challenge = _awaiting(tmp_path)
    clock.now = NOW + timedelta(minutes=5)  # the deadline is inclusive
    with pytest.raises(LedgerError):
        ledger.rebind_prepared(challenge.call, _newer(challenge.call))

    ledger, _, challenge = _awaiting(tmp_path / "denied")
    deny = ApprovalDecision(
        challenge.call.entry_id, challenge.call.hydrated_payload_hash, "local_user", False
    )
    assert ledger.resolve_approval(deny).status is WalStatus.DENIED
    with pytest.raises(LedgerError):
        ledger.rebind_prepared(challenge.call, _newer(challenge.call))

    ledger, _, challenge = _awaiting(tmp_path / "dispatched")
    _approve(ledger, challenge.call)
    ledger.authorize_dispatch(DispatchRequest(challenge.call))
    with pytest.raises(LedgerError):
        ledger.rebind_prepared(challenge.call, _newer(challenge.call))

    plain = LedgerStore(tmp_path / "plain" / "ledger.db")
    request = _request()
    reserved = plain.reserve_request(request)
    never_prepared = PreparedCall(
        reserved.entry_id,
        request,
        ("generation", 5),
        request.cloaked_args.sha256,
        PolicyAction.REQUIRE_APPROVAL,
    )
    with pytest.raises(LedgerError):
        plain.rebind_prepared(never_prepared, _newer(never_prepared))
