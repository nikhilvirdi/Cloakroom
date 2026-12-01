"""Unit tests for hexagonal port data structures."""

from datetime import datetime, timezone

import pytest

from cloakroom.ports.types import (
    Confidentiality,
    DeclassificationGrant,
    HandleMetadata,
    HydratedPreview,
    Integrity,
    PinStatus,
    PinVerificationResult,
    PolicyAction,
    PolicyDecision,
    ReversibilityClass,
    RollbackReport,
    SinkClass,
    SnapshotReceipt,
    TaintSource,
    ToolBinding,
    WalEntry,
    WalStatus,
)


def test_reversibility_class_values() -> None:
    """ReversibilityClass has expected string values."""
    assert ReversibilityClass.R0 == "R0"
    assert ReversibilityClass.R1 == "R1"
    assert ReversibilityClass.R2 == "R2"
    assert ReversibilityClass.R3 == "R3"
    assert ReversibilityClass.R4 == "R4"


def test_sink_class_values() -> None:
    """SinkClass has expected string values."""
    assert SinkClass.LOCAL_CLOSED == "LOCAL_CLOSED"
    assert SinkClass.LOCAL_DEVICE == "LOCAL_DEVICE"
    assert SinkClass.OPEN_WORLD == "OPEN_WORLD"
    assert SinkClass.EXTERNAL_RECIPIENT == "EXTERNAL_RECIPIENT"


def test_confidentiality_ordering() -> None:
    """Confidentiality levels are properly ordered."""
    assert Confidentiality.PUBLIC < Confidentiality.INTERNAL
    assert Confidentiality.INTERNAL < Confidentiality.CONFIDENTIAL


def test_integrity_ordering() -> None:
    """Integrity levels are properly ordered."""
    assert Integrity.UNTRUSTED < Integrity.LOCAL_VERIFIED
    assert Integrity.LOCAL_VERIFIED < Integrity.TRUSTED_USER


def test_tool_binding_defaults() -> None:
    """ToolBinding applies fail-closed defaults."""
    binding = ToolBinding(server_id="test", tool_name="example")
    assert binding.r_class == ReversibilityClass.R4
    assert binding.sink_class == SinkClass.OPEN_WORLD
    assert binding.egress_fields == ()
    assert binding.snapshot_kind == "none"
    assert binding.content_policy == "withhold_non_text"
    assert not binding.sandboxed_scratch


def test_tool_binding_immutable() -> None:
    """ToolBinding is frozen after construction."""
    binding = ToolBinding(server_id="test", tool_name="example")
    with pytest.raises(AttributeError):
        binding.r_class = ReversibilityClass.R0  # type: ignore[misc]


def test_handle_metadata_immutable() -> None:
    """HandleMetadata is frozen after construction."""
    meta = HandleMetadata(
        handle_token="[ACCT_1]",
        session_id="sess_123",
        entity_type="ACCT",
        confidentiality=Confidentiality.CONFIDENTIAL,
        integrity=Integrity.TRUSTED_USER,
        origin_entry_id="entry_1",
        allowed_sinks=frozenset([SinkClass.LOCAL_CLOSED]),
    )
    with pytest.raises(AttributeError):
        meta.handle_token = "[ACCT_2]"  # type: ignore[misc]


def test_taint_source_defaults() -> None:
    """TaintSource has expected defaults."""
    now = datetime.now(timezone.utc)
    source = TaintSource(
        source_id="src_1",
        tool_id="server.tool",
        integrity=Integrity.UNTRUSTED,
        introduced_at=now,
    )
    assert not source.dismissed_by_user


def test_policy_decision_construction() -> None:
    """PolicyDecision holds decision context."""
    decision = PolicyDecision(
        action=PolicyAction.REQUIRE_APPROVAL,
        reason_code="CONFIDENTIAL_TO_OPEN_WORLD",
        taint_lineage=("src_1", "src_2"),
        destination_flags=("UNKNOWN_DOMAIN",),
    )
    assert decision.action == PolicyAction.REQUIRE_APPROVAL
    assert len(decision.taint_lineage) == 2
    assert decision.destination_flags == ("UNKNOWN_DOMAIN",)


def test_pin_verification_result_ok() -> None:
    """PinVerificationResult for OK status."""
    result = PinVerificationResult(
        status=PinStatus.OK,
        structural_schema_hash="abc123",
        binding_hash="def456",
    )
    assert result.status == PinStatus.OK
    assert result.description_diff is None
    assert result.severity_reasons == ()


def test_snapshot_receipt_construction() -> None:
    """SnapshotReceipt captures pre-state reference."""
    receipt = SnapshotReceipt(
        pre_snapshot_ref="snap_123",
        pre_checksum="sha256:abc",
        snapshot_kind="fs",
    )
    assert receipt.snapshot_kind == "fs"
    assert receipt.pre_checksum.startswith("sha256:")


def test_rollback_report_construction() -> None:
    """RollbackReport captures restoration status."""
    report = RollbackReport(
        status="COMPENSATED",
        restored_entry_ids=("entry_1", "entry_2"),
    )
    assert report.status == "COMPENSATED"
    assert len(report.restored_entry_ids) == 2
    assert report.conflict_diff is None


def test_wal_entry_construction() -> None:
    """WalEntry captures complete ledger entry."""
    entry = WalEntry(
        seq_no=1,
        entry_id="entry_1",
        session_id="sess_1",
        tx_id="tx_1",
        jsonrpc_req_id="req_1",
        traceparent="00-abc-def-01",
        semantic_dedup_key=None,
        tool_id="server.tool",
        structural_schema_hash="hash1",
        binding_hash="hash2",
        reversibility_class=ReversibilityClass.R2,
        sink_class=SinkClass.LOCAL_CLOSED,
        taint_sources_in=(),
        taint_sources_out=(),
        cloaked_args_json="{}",
        cloaked_result_json=None,
        hydrated_payload_hash=None,
        pre_snapshot_ref=None,
        pre_checksum=None,
        post_checksum=None,
        status=WalStatus.AWAITING_APPROVAL,
        prev_hash="prev_hash",
        entry_hash="entry_hash",
        entry_signature=b"signature",
    )
    assert entry.seq_no == 1
    assert entry.status == WalStatus.AWAITING_APPROVAL
    assert entry.reversibility_class == ReversibilityClass.R2
