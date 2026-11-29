"""Regression tests for the private-to-public serialization boundaries."""

import json
import logging
import pickle
import sqlite3
import traceback
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal
from threading import Barrier
from typing import Any
from uuid import UUID

import pytest
from mcp.types import CallToolResult, TextContent
from pydantic import TypeAdapter
from pydantic_core import PydanticSerializationError

from cloakroom.contracts import (
    ApprovalBinding,
    ApprovalRequest,
    ApprovalStatus,
    ApprovalSummary,
    ApprovedPayload,
    BlockedRestore,
    CatalogMetrics,
    CheckedJson,
    CloakCandidate,
    EffectClass,
    GatewayDecision,
    GatewayEvent,
    GatewayEventType,
    RestoreBlockReason,
    Restored,
    TripwireOutcome,
    Withheld,
    WithholdReason,
    approval_schema_digest,
    check_for_publication,
)
from cloakroom.errors import GatewayError, PolicyError
from cloakroom.observability import LogLevel, configure_logging
from cloakroom.serialization import (
    serialize_audit_record,
    serialize_gateway_event,
    serialize_mcp_failure,
    serialize_mcp_result,
    serialize_mcp_withholding,
)

_PRIVATE = "synthetic-private-48390"
_NOW = datetime(2026, 11, 29, tzinfo=UTC)
_EVENT_ID = UUID("cce88254-4be6-4a91-842e-c5267dcbef27")


def _binding(**overrides: object) -> ApprovalBinding:
    fields: dict[str, Any] = {
        "approval_id": "ap_example",
        "host_scope_id": "host_1",
        "vault_profile_id": "vault_1",
        "vault_generation_id": "gen_1",
        "effect": EffectClass.EXTERNAL,
        "policy_revision_id": "policy_1",
        "execution_revision_id": "tool_rev_1",
        "server_identity": "mail_drafts",
        "connection_epoch_id": "connection_1",
        "tool_name": "send_draft",
        "input_schema_digest": approval_schema_digest({"type": "object"}),
        "process_epoch_id": "process_1",
        "expires_at_ns": 30_000,
    }
    fields.update(overrides)
    return ApprovalBinding(**fields)


def _checked_json(text: str) -> CheckedJson:
    checked = check_for_publication(CloakCandidate(text), tripwire=lambda _: TripwireOutcome.CLEAN)
    assert isinstance(checked, CheckedJson)
    return checked


@pytest.fixture
def private_approval() -> ApprovalRequest:
    return ApprovalRequest(
        binding=_binding(),
        restored_arguments={"draft": [{"recipient": f"{_PRIVATE}-recipient"}]},
        cloaked_arguments={"draft": [{"note": f"{_PRIVATE}-candidate"}]},
        risk_flags=[f"{_PRIVATE}-flag"],
        created_at=_NOW,
    )


def test_private_records_refuse_generic_serialization(private_approval: ApprovalRequest) -> None:
    records = [
        private_approval,
        private_approval.approve(
            private_approval.payload_hash, current_binding=_binding(), now_ns=1
        ),
        CloakCandidate(f'{{"candidate":"{_PRIVATE}"}}'),
        Restored({"nested": {"recipient": _PRIVATE}}, [], True),
    ]

    @dataclass
    class AccidentalEnvelope:
        payload: object

    for record in records:
        assert _PRIVATE not in repr(record)
        assert _PRIVATE not in str(record)
        with pytest.raises(TypeError) as failure:
            asdict(record)  # type: ignore[call-overload]
        assert _PRIVATE not in str(failure.value)
        with pytest.raises(TypeError) as failure:
            asdict(AccidentalEnvelope(record))
        assert _PRIVATE not in str(failure.value)
        with pytest.raises(TypeError) as failure:
            json.dumps({"nested": [record]}, default=vars)
        assert _PRIVATE not in str(failure.value)
        with pytest.raises(TypeError) as failure:
            pickle.dumps(record)
        assert _PRIVATE not in str(failure.value)
        with pytest.raises(PydanticSerializationError) as serialization_failure:
            TypeAdapter(Any).dump_json({"nested": [record]})
        assert _PRIVATE not in str(serialization_failure.value)

    assert f"{_PRIVATE}-recipient".encode() in private_approval.restored_arguments


def test_event_and_audit_serialize_only_the_public_projection(
    private_approval: ApprovalRequest,
) -> None:
    event = GatewayEvent(
        event_id=_EVENT_ID,
        event_type=GatewayEventType.APPROVAL_REQUESTED,
        timestamp=_NOW,
        tool_id=_checked_json('"mail_drafts.send_draft"'),
        effect=private_approval.effect,
        cloud_view=_checked_json('{"recipient":"[EMAIL_1]"}'),
        approval=ApprovalSummary(_checked_json('"ap_example"'), private_approval.status),
        entity_count=1,
        catalog_metrics=CatalogMetrics(1, 7, 35, 430),
    )
    public = {
        "event_id": str(_EVENT_ID),
        "event_type": "approval_requested",
        "timestamp": _NOW.isoformat(),
        "tool_id": "mail_drafts.send_draft",
        "effect": "external",
        "cloud_view": {"recipient": "[EMAIL_1]"},
        "approval_id": "ap_example",
        "approval_status": "pending",
        "entity_count": 1,
        "tripwire_passed": True,
        "latency_ms": 0.0,
    }
    event_json = serialize_gateway_event(event)
    assert json.loads(event_json) == {
        **public,
        "catalog_metrics": {
            "exposed_tools": 1,
            "total_tools": 7,
            "exposed_tokens_approx": 35,
            "total_tokens_approx": 430,
        },
    }

    audit_json = serialize_audit_record(event)
    with closing(sqlite3.connect(":memory:")) as database, database:
        database.execute("CREATE TABLE audit (record TEXT NOT NULL)")
        database.execute("INSERT INTO audit VALUES (?)", (audit_json,))
        (persisted,) = database.execute("SELECT record FROM audit").fetchone()
    assert json.loads(persisted) == public
    assert _PRIVATE not in event_json + persisted + repr(event)

    diagnostic = serialize_gateway_event(
        GatewayEvent(
            _EVENT_ID,
            GatewayEventType.ERROR,
            _NOW,
            decision=GatewayDecision.ERROR,
        )
    )
    assert json.loads(diagnostic)["decision"] == "error"
    assert "tripwire_passed" not in json.loads(diagnostic)


@pytest.mark.parametrize(
    "field",
    ["approval", "cloud_view", "decision", "tool_id", "event_id", "event_type", "catalog_metrics"],
)
def test_event_rejects_private_objects_and_unchecked_metadata(
    field: str, private_approval: ApprovalRequest
) -> None:
    fields: dict[str, Any] = {
        "event_id": _EVENT_ID,
        "event_type": GatewayEventType.TOOL_CALL,
        "timestamp": _NOW,
    }
    fields[field] = private_approval if field == "approval" else _PRIVATE

    with pytest.raises(GatewayError) as failure:
        GatewayEvent(**fields)

    assert _PRIVATE not in "".join(traceback.format_exception(failure.value))


@pytest.mark.parametrize("text", ["[]", '"[EMAIL_1]"', "1.23e+04", "true", "null"])
def test_mcp_result_rejects_non_object_checked_values(text: str) -> None:
    with pytest.raises(GatewayError):
        serialize_mcp_result(_checked_json(text))


def test_mcp_object_envelope_matches_locked_sdk() -> None:
    checked = _checked_json(' \t{ "recipient": ["[EMAIL_1]"] }\t ')
    result = CallToolResult.model_validate_json(serialize_mcp_result(checked, is_error=True))
    (block,) = result.content
    assert isinstance(block, TextContent)
    assert block.text == '{ "recipient": ["[EMAIL_1]"] }'
    assert json.loads(block.text) == result.structured_content
    assert result.is_error


def test_mcp_serialization_has_one_checked_value_for_structured_and_text() -> None:
    candidate = CloakCandidate(f'{{"still_private":["{_PRIVATE}"]}}')
    with pytest.raises(GatewayError):
        serialize_mcp_result(candidate)  # type: ignore[arg-type]
    unchecked: Any = {"still_private": [_PRIVATE]}
    with pytest.raises(GatewayError):
        serialize_mcp_result(unchecked)
    with pytest.raises(GatewayError):
        serialize_mcp_result(_checked_json('"[EMAIL_1]"'))

    checked = _checked_json('{"recipient":"[EMAIL_1]","amount":9007199254740993.000001}')
    wire = serialize_mcp_result(checked)
    result = json.loads(wire, parse_float=Decimal)
    assert result == {
        "content": [{"type": "text", "text": checked.as_json()}],
        "isError": False,
        "structuredContent": {
            "recipient": "[EMAIL_1]",
            "amount": Decimal("9007199254740993.000001"),
        },
    }
    assert (
        json.loads(result["content"][0]["text"], parse_float=Decimal) == result["structuredContent"]
    )
    assert _PRIVATE not in wire
    assert "[EMAIL_1]" not in repr(checked)


@pytest.mark.parametrize(
    "text",
    [
        f'{{"raw":"{_PRIVATE}"',
        f'{{"raw":"{_PRIVATE}",\n"other": true}}',
        f'{{"x":"{_PRIVATE}","\\u0078":2}}',
        f'{{"x":"{_PRIVATE}","extra":NaN}}',
        f'{{"x":"{_PRIVATE}","extra":"\\ud800"}}',
    ],
)
def test_checked_json_errors_are_sanitised_without_retaining_a_cause(text: str) -> None:
    with pytest.raises(GatewayError) as failure:
        CloakCandidate(text)

    assert failure.value.__cause__ is None
    assert failure.value.__context__ is None
    assert _PRIVATE not in "".join(traceback.format_exception(failure.value))


def test_mcp_failure_and_diagnostics_do_not_expose_exception_or_arguments(
    private_approval: ApprovalRequest,
    application_logger: logging.Logger,
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging(LogLevel.DEBUG)
    try:
        raise ValueError(_PRIVATE)
    except ValueError:
        application_logger.exception("private approval: %r", private_approval)
        wire = serialize_mcp_failure()
        with pytest.raises(GatewayError) as failure:
            serialize_mcp_result(private_approval)  # type: ignore[arg-type]

    assert _PRIVATE not in "".join(traceback.format_exception(failure.value))

    assert json.loads(wire) == {
        "content": [{"type": "text", "text": GatewayError.message}],
        "isError": True,
    }
    assert _PRIVATE not in wire + capsys.readouterr().err


def test_approval_summary_has_no_private_preview_fields() -> None:
    summary = ApprovalSummary(_checked_json('"ap_example"'), ApprovalStatus.APPROVED)
    assert not hasattr(summary, "restored_arguments")
    assert not hasattr(summary, "payload_hash")
    with pytest.raises(TypeError):
        asdict(summary)


def test_approval_freezes_nested_inputs_and_rechecks_outgoing_arguments() -> None:
    source = {"draft": {"attachments": [{"name": "reviewed"}]}}
    display = {"subject": ["reviewed"]}
    flags = ["IDENTIFIER_EXPOSURE"]
    request = ApprovalRequest(
        binding=_binding(),
        restored_arguments=source,
        cloaked_arguments={},
        reviewed_action=display,
        risk_flags=flags,
        created_at=_NOW,
    )
    digest = request.payload_hash
    approved = request.approve(digest, current_binding=_binding(), now_ns=1)
    source["draft"]["attachments"][0]["name"] = _PRIVATE
    display["subject"][0] = _PRIVATE
    flags[0] = _PRIVATE

    assert request.payload_hash == digest
    assert request.reviewed_action == b'{"subject":["reviewed"]}'
    assert request.risk_flags == ("IDENTIFIER_EXPOSURE",)
    with pytest.raises(AttributeError):
        request.restored_arguments = b"{}"
    with pytest.raises(AttributeError):
        request.payload_hash = "0" * 64
    with pytest.raises(PolicyError):
        approved.arguments_for_handoff(source, current_binding=_binding(), now_ns=2)
    with pytest.raises(PolicyError):
        request.approve("0" * 64, current_binding=_binding(), now_ns=1)

    assert (
        approved.arguments_for_handoff(
            b' { "draft": { "attachments": [{ "name": "reviewed" }] } } ',
            current_binding=_binding(),
            now_ns=2,
        )
        == b'{"draft":{"attachments":[{"name":"reviewed"}]}}'
    )


def test_approval_digest_has_documented_framing_and_preserves_number_spelling() -> None:
    request = ApprovalRequest(
        binding=_binding(),
        restored_arguments=r'{"draft": { "text":"a\n", "amount": -0.00E+07 }}',
        cloaked_arguments={},
        reviewed_action={"subject": "reviewed"},
        created_at=_NOW,
    )
    assert request.restored_arguments == b'{"draft":{"amount":-0.00E+07,"text":"a\\u000a"}}'
    assert (
        request.payload_hash == "38d1348fb5c5745b5afcc7e23e09696775c25792fe975ca9963009071bc8830d"
    )
    approved = request.approve(request.payload_hash, current_binding=_binding(), now_ns=1)
    with pytest.raises(PolicyError):
        approved.arguments_for_handoff(
            request.restored_arguments.replace(b"E+", b"e+"), current_binding=_binding(), now_ns=2
        )
    updated_preview = ApprovalRequest(
        binding=_binding(),
        restored_arguments=request.restored_arguments,
        cloaked_arguments={},
        reviewed_action={"subject": "different"},
        created_at=_NOW,
    )
    with pytest.raises(PolicyError):
        updated_preview.approve(request.payload_hash, current_binding=_binding(), now_ns=1)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("approval_id", "ap_other"),
        ("host_scope_id", "host_other"),
        ("vault_profile_id", "vault_other"),
        ("vault_generation_id", "gen_other"),
        ("effect", EffectClass.UNKNOWN),
        ("policy_revision_id", "policy_other"),
        ("execution_revision_id", "tool_rev_other"),
        ("server_identity", "other_server"),
        ("connection_epoch_id", "connection_other"),
        ("tool_name", "other_tool"),
        ("input_schema_digest", b"x" * 32),
        ("process_epoch_id", "process_other"),
        ("expires_at_ns", 30_001),
    ],
)
def test_current_approval_binding_must_match_at_decision_and_handoff(
    field: str, value: object, private_approval: ApprovalRequest
) -> None:
    pending = private_approval
    approved = pending.approve(pending.payload_hash, current_binding=_binding(), now_ns=1)
    changed = _binding(**{field: value})
    with pytest.raises(PolicyError):
        pending.approve(pending.payload_hash, current_binding=changed, now_ns=1)
    with pytest.raises(PolicyError):
        approved.arguments_for_handoff(
            pending.restored_arguments, current_binding=changed, now_ns=2
        )


def test_approval_binds_separate_server_identity_and_tool_name() -> None:
    expected = _binding(server_identity="mail.drafts", tool_name="send")
    ambiguous = _binding(server_identity="mail", tool_name="drafts.send")
    request = ApprovalRequest(
        binding=expected, restored_arguments={}, cloaked_arguments={}, created_at=_NOW
    )
    assert (request.server_identity, request.tool_name) == ("mail.drafts", "send")
    with pytest.raises(PolicyError):
        request.approve(request.payload_hash, current_binding=ambiguous, now_ns=1)
    grant = request.approve(request.payload_hash, current_binding=expected, now_ns=1)
    with pytest.raises(PolicyError):
        grant.arguments_for_handoff({}, current_binding=ambiguous, now_ns=2)
    assert grant.arguments_for_handoff({}, current_binding=expected, now_ns=2) == b"{}"


def test_grant_starts_complete_and_rejects_state_mutation(
    private_approval: ApprovalRequest,
) -> None:
    pending = private_approval
    initial_status = pending.status
    assert initial_status is ApprovalStatus.PENDING
    with pytest.raises(AttributeError):
        pending._grant_issued = False
    grant = pending.approve(pending.payload_hash, current_binding=_binding(), now_ns=1)
    assert pending.status is ApprovalStatus.APPROVED
    assert grant._handed_off is False

    for field, value in {"_request": pending, "_digest": "0" * 64, "_handed_off": False}.items():
        with pytest.raises(AttributeError):
            setattr(grant, field, value)
        with pytest.raises(AttributeError):
            delattr(grant, field)
    with pytest.raises(PolicyError):
        ApprovalRequest.__init__(
            pending,
            binding=_binding(),
            restored_arguments={},
            cloaked_arguments={},
            created_at=_NOW,
        )
    assert (
        grant.arguments_for_handoff(
            pending.restored_arguments, current_binding=_binding(), now_ns=2
        )
        == pending.restored_arguments
    )
    assert grant._handed_off is True
    with pytest.raises(AttributeError):
        grant._handed_off = False
    with pytest.raises(PolicyError):
        grant.arguments_for_handoff(
            pending.restored_arguments, current_binding=_binding(), now_ns=2
        )


def test_approval_exact_deadline_blocks_late_decision_and_dispatch(
    private_approval: ApprovalRequest,
) -> None:
    pending = private_approval
    approved = pending.approve(pending.payload_hash, current_binding=_binding(), now_ns=29_999)
    with pytest.raises(PolicyError):
        pending.approve(pending.payload_hash, current_binding=_binding(), now_ns=30_000)
    with pytest.raises(PolicyError):
        approved.arguments_for_handoff(
            pending.restored_arguments, current_binding=_binding(), now_ns=30_000
        )
    with pytest.raises(PolicyError):
        ApprovedPayload()


@pytest.mark.parametrize(
    "document",
    [
        r'{"draft":{"secret":"synthetic-private-48390","secr\u0065t":2}}',
        '{"draft":{"value":NaN}}',
        r'{"draft":{"value":"\ud800"}}',
        {"draft": {"value": 1.01}},
        {"draft": {1: "wrong key type"}},
        b"\xef\xbb\xbf{}",
        b'{"invalid":"\xff"}',
        b'{"array":' + b"[" * 65 + b"0" + b"]" * 65 + b"}",
        b'{"too_large":"' + b"a" * 1_048_576 + b'"}',
    ],
)
def test_approval_rejects_unsafe_or_lossy_arguments(document: object) -> None:
    with pytest.raises(PolicyError) as failure:
        ApprovalRequest(
            binding=_binding(),
            restored_arguments=document,
            cloaked_arguments={},
            created_at=_NOW,
        )
    assert _PRIVATE not in "".join(traceback.format_exception(failure.value))
    assert failure.value.__context__ is None


def test_restored_arguments_are_an_immutable_snapshot() -> None:
    source = {"draft": {"recipients": [_PRIVATE]}}
    result = Restored(source, [], True)
    expected = b'{"draft":{"recipients":["' + _PRIVATE.encode() + b'"]}}'
    source["draft"]["recipients"][0] = "changed"
    assert result.restored_arguments == expected
    with pytest.raises(AttributeError):
        result.restored_arguments = b"{}"
    assert Restored(b'{"amount": 9007199254740993.000001}', [], False).restored_arguments == (
        b'{"amount":9007199254740993.000001}'
    )


@pytest.mark.parametrize("document", [b"[]", b'{"x":1,"x":2}', {"price": 1.01}])
def test_restored_rejects_invalid_or_lossy_argument_objects(
    document: dict[str, Any] | bytes,
) -> None:
    with pytest.raises(GatewayError) as failure:
        Restored(document, [], False)
    assert failure.value.__cause__ is None
    assert failure.value.__context__ is None


def test_blocked_restore_cannot_hold_arguments_or_raw_placeholder_values() -> None:
    blocked = BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)
    assert not hasattr(blocked, "restored_arguments")
    assert not hasattr(blocked, "unknown_placeholders")
    invalid: dict[str, Any] = {
        "reason": RestoreBlockReason.INVALID_PLACEHOLDER,
        "restored_arguments": {"nested": [_PRIVATE]},
    }
    with pytest.raises(TypeError) as failure:
        BlockedRestore(**invalid)
    assert _PRIVATE not in str(failure.value)

    with pytest.raises(GatewayError) as gateway_failure:
        BlockedRestore(_PRIVATE)  # type: ignore[arg-type]
    assert _PRIVATE not in str(gateway_failure.value)


def test_publication_rechecks_recloaked_bytes_and_withholds_on_second_hit() -> None:
    original = CloakCandidate(f'{{"name":"{_PRIVATE}"}}')
    safe = CloakCandidate('{"name":"[PERSON_1]"}')
    calls: list[str] = []

    def check(text: str) -> TripwireOutcome:
        calls.append(text)
        return TripwireOutcome.HIT if _PRIVATE in text else TripwireOutcome.CLEAN

    def keep_candidate(_text: str) -> CloakCandidate:
        return original

    withheld = check_for_publication(original, tripwire=check, recloak=keep_candidate)
    assert withheld == Withheld(WithholdReason.TRIPWIRE_HIT)
    assert len(calls) == 2
    assert json.loads(serialize_mcp_withholding(withheld)) == {
        "content": [{"type": "text", "text": "Payload withheld."}],
        "isError": True,
    }
    with pytest.raises(GatewayError):
        serialize_mcp_result(withheld)  # type: ignore[arg-type]

    calls.clear()
    checked = check_for_publication(original, tripwire=check, recloak=lambda _: safe)
    assert isinstance(checked, CheckedJson)
    assert calls == [f'{{"name":"{_PRIVATE}"}}', '{"name":"[PERSON_1]"}']
    assert _PRIVATE not in serialize_mcp_result(checked)


def test_missing_or_failed_verification_cannot_create_publishable_json() -> None:
    candidate = CloakCandidate(f'{{"key":"{_PRIVATE}"}}')
    with pytest.raises(GatewayError):
        CheckedJson()
    unchecked_object = object.__new__(CheckedJson)
    with pytest.raises(AttributeError):
        unchecked_object._text = candidate._text
    with pytest.raises(GatewayError):
        GatewayEvent(
            _EVENT_ID,
            GatewayEventType.TOOL_CALL,
            _NOW,
            cloud_view=candidate,  # type: ignore[arg-type]
        )
    with pytest.raises(GatewayError):
        GatewayEvent(
            _EVENT_ID,
            GatewayEventType.TOOL_CALL,
            _NOW,
            cloud_view=_checked_json("{}"),
            decision=GatewayDecision.WITHHELD,
        )
    with pytest.raises(GatewayError):
        Withheld(_PRIVATE)  # type: ignore[arg-type]

    def broken_check(_text: str) -> TripwireOutcome:
        raise ValueError(_PRIVATE)

    result = check_for_publication(candidate, tripwire=broken_check)
    assert result == Withheld(WithholdReason.PIPELINE_FAILURE)

    def invalid_check(_text: str) -> Any:
        return True

    assert check_for_publication(candidate, tripwire=invalid_check) == result
    assert _PRIVATE not in repr(result)


def test_concurrent_decisions_and_handoffs_consume_only_one_grant(
    private_approval: ApprovalRequest,
) -> None:
    pending = private_approval
    barrier = Barrier(2)

    def approve() -> ApprovedPayload | None:
        barrier.wait(timeout=5)
        try:
            return pending.approve(pending.payload_hash, current_binding=_binding(), now_ns=1)
        except PolicyError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions = [pool.submit(approve) for _ in range(2)]
        grants = [grant for decision in decisions if (grant := decision.result()) is not None]
    assert len(grants) == 1
    assert pending.status is ApprovalStatus.APPROVED
    winner = grants[0]

    def handoff() -> bytes | None:
        barrier.wait(timeout=5)
        try:
            return winner.arguments_for_handoff(
                pending.restored_arguments, current_binding=_binding(), now_ns=2
            )
        except PolicyError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        dispatches = [pool.submit(handoff) for _ in range(2)]
        handoffs = [result for dispatch in dispatches if (result := dispatch.result()) is not None]
    assert handoffs == [pending.restored_arguments]
