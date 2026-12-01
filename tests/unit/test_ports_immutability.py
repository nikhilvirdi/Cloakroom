"""Regression tests for stable shared metadata and private projections."""

import json
import logging
import pickle
import traceback
from dataclasses import asdict, dataclass, fields, replace
from datetime import UTC, datetime, timedelta, tzinfo
from types import MappingProxyType
from typing import Any, cast

import pytest

from cloakroom.contracts import CloakedEntity, Restored
from cloakroom.errors import LedgerError, PolicyError, RegistryError, SnapshotError
from cloakroom.ports import (
    ApprovalChallenge,
    ApprovalDecision,
    CanonicalPayload,
    Confidentiality,
    DeclassificationGrant,
    DispatchAuthorization,
    DispatchRequest,
    HandleMetadata,
    HydratedPreview,
    Integrity,
    PinStatus,
    PinVerificationResult,
    PolicyAction,
    PolicyDecision,
    PreparedCall,
    ReversibilityClass,
    RollbackReport,
    SinkClass,
    SnapshotAuthorization,
    SnapshotReceipt,
    SnapshotTarget,
    TaintSource,
    ToolBinding,
    ToolRequest,
    WalEntry,
    WalStatus,
)

_PRIVATE = "synthetic-private-value"
_NOW = datetime(2026, 1, 1, tzinfo=UTC)


def test_binding_snapshot_and_digest_are_independent_of_caller_data() -> None:
    inverse_args = {"destination": "$.source", "source": "$.destination"}
    selectors = ["$.destination"]
    patterns = ["^generated "]
    binding = ToolBinding(
        "server",
        "update",
        inverse_arg_map=MappingProxyType(inverse_args),
        egress_fields=cast(tuple[str, ...], selectors),
        dynamic_description_patterns=cast(tuple[str, ...], patterns),
    )
    projection = binding.as_pin_record()
    original = CanonicalPayload(projection)
    assert projection.keys() == {field.name for field in fields(binding)}

    inverse_args["destination"] = "$.changed"
    selectors.clear()
    patterns[0] = "^changed "
    cast(dict[str, str], projection["inverse_arg_map"]).clear()
    cast(list[str], projection["egress_fields"]).append("$.changed")
    projection["r_class"] = "R0"
    assert binding.inverse_arg_map["destination"] == "$.source"
    assert binding.egress_fields == ("$.destination",)
    assert binding.dynamic_description_patterns == ("^generated ",)
    assert CanonicalPayload(binding.as_pin_record()).sha256 == original.sha256

    with pytest.raises(TypeError):
        cast(dict[str, str], binding.inverse_arg_map)["extra"] = "$.changed"
    with pytest.raises(AttributeError):
        binding.r_class = ReversibilityClass.R0  # type: ignore[misc]
    with pytest.raises(TypeError):
        vars(binding)
    with pytest.raises(RegistryError):
        ToolBinding.__init__(binding, "changed", "changed")
    with pytest.raises(TypeError):
        binding.__setstate__(["changed"])

    same = replace(binding, inverse_arg_map=dict(reversed(tuple(binding.inverse_arg_map.items()))))
    changed = replace(binding, inverse_arg_map={"destination": "$.other"})
    assert same == binding
    assert CanonicalPayload(same.as_pin_record()).sha256 == original.sha256
    assert CanonicalPayload(changed.as_pin_record()).sha256 != original.sha256


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("inverse_arg_map", {"destination": [_PRIVATE]}),
        ("egress_fields", ([_PRIVATE],)),
        ("dynamic_description_patterns", _PRIVATE),
        ("snapshot_target", [_PRIVATE]),
    ],
)
def test_binding_rejects_mutable_or_malformed_fields_without_echo(
    field: str, value: object
) -> None:
    with pytest.raises(RegistryError) as caught:
        replace(ToolBinding("server", "update"), **{field: cast(Any, value)})
    assert _PRIVATE not in str(caught.value)
    assert _PRIVATE not in "".join(traceback.format_exception(caught.value))


def test_collection_dtos_copy_lists_sets_and_signature() -> None:
    lineage = ["entry"]
    flags = ["REVIEW"]
    sinks = {SinkClass.LOCAL_CLOSED}
    signature = bytearray(b"signature")
    decision = PolicyDecision(
        PolicyAction.ALLOW, "LOCAL", cast(tuple[str, ...], lineage), cast(tuple[str, ...], flags)
    )
    metadata = HandleMetadata(
        "[PERSON_1]",
        "session",
        "PERSON",
        Confidentiality.CONFIDENTIAL,
        Integrity.UNTRUSTED,
        "entry",
        cast(frozenset[SinkClass], sinks),
    )
    pin = PinVerificationResult(
        PinStatus.OK, "structural", "binding", severity_reasons=cast(tuple[str, ...], flags)
    )
    undo = RollbackReport("COMPENSATED", cast(tuple[str, ...], lineage))
    row = WalEntry(
        seq_no=1,
        entry_id="entry",
        session_id="session",
        tx_id="tx",
        jsonrpc_req_id="req",
        traceparent="",
        semantic_dedup_key=None,
        tool_id="server.update",
        structural_schema_hash="schema",
        binding_hash="binding",
        reversibility_class=ReversibilityClass.R2,
        sink_class=SinkClass.LOCAL_CLOSED,
        taint_sources_in=cast(tuple[str, ...], lineage),
        taint_sources_out=cast(tuple[str, ...], flags),
        cloaked_args_json="{}",
        cloaked_result_json=None,
        hydrated_payload_hash=None,
        pre_snapshot_ref=None,
        pre_checksum=None,
        post_checksum=None,
        status=WalStatus.COMMITTED,
        prev_hash="prev",
        entry_hash="hash",
        entry_signature=cast(bytes, signature),
    )

    lineage.clear()
    flags.clear()
    sinks.add(SinkClass.OPEN_WORLD)
    signature[0] = 0

    assert decision.taint_lineage == undo.restored_entry_ids == row.taint_sources_in == ("entry",)
    assert (
        decision.destination_flags == pin.severity_reasons == row.taint_sources_out == ("REVIEW",)
    )
    assert metadata.allowed_sinks == frozenset({SinkClass.LOCAL_CLOSED})
    assert row.entry_signature == b"signature"
    with pytest.raises(LedgerError):
        replace(row, entry_signature=cast(bytes, 4))


def test_policy_timestamps_snapshot_the_instant() -> None:
    class MutableZone(tzinfo):
        hours = 2

        def utcoffset(self, dt: datetime | None) -> timedelta:
            return timedelta(hours=self.hours)

        def dst(self, dt: datetime | None) -> None:
            return None

        def tzname(self, dt: datetime | None) -> str:
            return "test"

    zone = MutableZone()
    caller_time = datetime(2026, 1, 1, 2, tzinfo=zone)
    source = TaintSource("source", "tool", Integrity.UNTRUSTED, caller_time)
    grant = DeclassificationGrant("grant", "destination", _PRIVATE, caller_time, "local")
    zone.hours = 7
    assert source.introduced_at == grant.expires_at == _NOW
    assert source.introduced_at.tzinfo is grant.expires_at.tzinfo is UTC
    with pytest.raises(PolicyError):
        TaintSource("source", "tool", Integrity.UNTRUSTED, caller_time.replace(tzinfo=None))


def test_private_execution_and_review_records_require_explicit_access(
    application_logger: logging.Logger, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = CanonicalPayload({"target": _PRIVATE})
    request = ToolRequest(
        "session",
        1,
        "tx",
        "server",
        "update",
        "a" * 64,
        "b" * 64,
        ReversibilityClass.R2,
        SinkClass.LOCAL_CLOSED,
        payload,
        idempotency_nonce=_PRIVATE,
    )
    call = PreparedCall(
        "entry", request, ("vault", 1), payload.sha256, PolicyAction.REQUIRE_APPROVAL
    )
    snapshot_authorization = SnapshotAuthorization(call)
    target = SnapshotTarget(snapshot_authorization, "fs", _PRIVATE)
    receipt = SnapshotReceipt("opaque-ref", "a" * 64, "fs", call.entry_id, payload.sha256)
    dispatch = DispatchRequest(call, receipt)
    preview = HydratedPreview(payload.sha256, _PRIVATE)
    approval = ApprovalDecision(call.entry_id, payload.sha256, _PRIVATE, True)
    grant = DeclassificationGrant("grant", "destination", _PRIVATE, _NOW, "local")
    rollback = RollbackReport("CONFLICT_STALE_STATE", (), _PRIVATE)
    pin = PinVerificationResult(PinStatus.QUARANTINED_SCHEMA_DRIFT, "schema", "binding", _PRIVATE)

    @dataclass
    class Envelope:
        record: object

    records = (
        payload,
        request,
        call,
        ApprovalChallenge(call, _NOW),
        snapshot_authorization,
        target,
        dispatch,
        DispatchAuthorization(dispatch),
        preview,
        approval,
        grant,
        rollback,
        pin,
    )
    for record in records:
        assert _PRIVATE not in repr(record)
        assert _PRIVATE not in str(record)
        assert _PRIVATE not in json.dumps(record, default=repr)
        with pytest.raises(TypeError):
            json.dumps(record)
        with pytest.raises(TypeError):
            pickle.dumps(record)
        with pytest.raises(TypeError):
            asdict(Envelope(record))
        application_logger.warning("review %s %r", record, record)

    assert (
        preview.escaped_plain_text == target.locator_for_snapshot() == approval.approver == _PRIVATE
    )
    assert grant.target_value == rollback.conflict_diff == pin.description_diff == _PRIVATE
    with pytest.raises(SnapshotError) as caught:
        SnapshotTarget(snapshot_authorization, "fs", _PRIVATE + "\0")
    assert _PRIVATE not in "".join(traceback.format_exception(caught.value))
    application_logger.warning("failure %s", caught.value)
    assert _PRIVATE not in capsys.readouterr().err


def test_existing_restore_record_copies_and_validates_placeholder_records() -> None:
    entity = CloakedEntity("[PERSON_1]", "PERSON", "contextual", "restore")
    items = [entity]
    restored = Restored(b"{}", items, False)
    items.clear()
    assert restored.used_placeholders == (entity,)
    with pytest.raises(TypeError):
        vars(entity)
