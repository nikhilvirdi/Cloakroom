"""Shared data structures for CloakKernel v2.1 hexagonal ports."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum, StrEnum
from typing import Literal


class ReversibilityClass(StrEnum):
    """Tool reversibility classification for effect policy and rollback."""

    R0 = "R0"  # Pure read (never cached)
    R1 = "R1"  # Ephemeral / idempotent scratch
    R2 = "R2"  # Local mutable (pre-state snapshot + checksum LIFO undo)
    R3 = "R3"  # Compensable via declared inverse_tool
    R4 = "R4"  # Irreversible external effect (mandatory approval)


class SinkClass(StrEnum):
    """Data destination classification for policy decisions."""

    LOCAL_CLOSED = "LOCAL_CLOSED"
    LOCAL_DEVICE = "LOCAL_DEVICE"
    OPEN_WORLD = "OPEN_WORLD"
    EXTERNAL_RECIPIENT = "EXTERNAL_RECIPIENT"


class Confidentiality(IntEnum):
    """Confidentiality tier for handle-wrapped data."""

    PUBLIC = 0
    INTERNAL = 1
    CONFIDENTIAL = 2


class Integrity(IntEnum):
    """Integrity tier for data sources."""

    UNTRUSTED = 0
    LOCAL_VERIFIED = 1
    TRUSTED_USER = 2


class PolicyAction(StrEnum):
    """Policy engine decision outcomes."""

    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    HARD_DENY = "HARD_DENY"


class WalStatus(StrEnum):
    """Ledger entry lifecycle states."""

    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    DISPATCHED = "DISPATCHED"
    COMMITTED = "COMMITTED"
    UNCERTAIN = "UNCERTAIN"
    FAILED = "FAILED"
    COMPENSATED = "COMPENSATED"
    COMPENSATION_CONFLICT = "COMPENSATION_CONFLICT"
    COMPENSATION_FAILED = "COMPENSATION_FAILED"
    DENIED = "DENIED"


class PinStatus(StrEnum):
    """DriftWatch pin verification outcomes."""

    OK = "OK"
    LOW_SEVERITY_DRIFT = "LOW_SEVERITY_DRIFT"
    QUARANTINED_SCHEMA_DRIFT = "QUARANTINED_SCHEMA_DRIFT"


@dataclass(frozen=True)
class ToolBinding:
    """Curated tool metadata and reversibility/sink classification."""

    server_id: str
    tool_name: str
    r_class: ReversibilityClass = ReversibilityClass.R4
    sink_class: SinkClass = SinkClass.OPEN_WORLD
    egress_fields: tuple[str, ...] = ()
    snapshot_kind: Literal["none", "fs", "sqlite"] = "none"
    snapshot_target: str | None = None
    quiescence_model: Literal["coordinated", "between_calls", "unsafe"] = "unsafe"
    sandboxed_scratch: bool = False
    inverse_tool: str | None = None
    inverse_arg_map: dict[str, str] = field(default_factory=dict)
    reconcile_probe: str | None = None
    content_policy: Literal["withhold_non_text", "allow_media"] = "withhold_non_text"
    dynamic_description_patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class HandleMetadata:
    """Session-bound handle metadata for vault-issued tokens."""

    handle_token: str
    session_id: str
    entity_type: str
    confidentiality: Confidentiality
    integrity: Integrity
    origin_entry_id: str
    allowed_sinks: frozenset[SinkClass]


@dataclass(frozen=True)
class HydratedPreview:
    """Tamper-evident hydrated payload preview for Control Room."""

    hydrated_payload_hash: str  # SHA-256(canonical_json(hydrated_args))
    escaped_plain_text: str  # Strictly plain-text preview for Control Room


@dataclass(frozen=True)
class TaintSource:
    """Per-source taint tracking record."""

    source_id: str
    tool_id: str
    integrity: Integrity
    introduced_at: datetime
    dismissed_by_user: bool = False


@dataclass(frozen=True)
class DeclassificationGrant:
    """Time-limited policy override grant."""

    grant_id: str
    scope: Literal["single_action", "destination", "source"]
    target_value: str
    expires_at: datetime
    approved_by: str


@dataclass(frozen=True)
class PolicyDecision:
    """Policy engine evaluation result."""

    action: PolicyAction
    reason_code: str
    taint_lineage: tuple[str, ...]
    destination_flags: tuple[str, ...] = ()  # e.g., "UNKNOWN_DOMAIN", "HOMOGLYPH_WARNING"


@dataclass(frozen=True)
class PinVerificationResult:
    """DriftWatch pin verification result."""

    status: PinStatus
    structural_schema_hash: str
    binding_hash: str
    description_diff: str | None = None
    severity_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class SnapshotReceipt:
    """Pre-state snapshot receipt for LIFO rollback."""

    pre_snapshot_ref: str
    pre_checksum: str
    snapshot_kind: Literal["fs", "sqlite"]


@dataclass(frozen=True)
class RollbackReport:
    """LIFO rollback verification report."""

    status: Literal["COMPENSATED", "CONFLICT_STALE_STATE", "COMPENSATION_FAILED"]
    restored_entry_ids: tuple[str, ...]
    conflict_diff: str | None = None
    synthetic_notice: str | None = None


@dataclass(frozen=True)
class WalEntry:
    """Append-only ledger entry with hash chain."""

    seq_no: int
    entry_id: str
    session_id: str
    tx_id: str
    jsonrpc_req_id: str
    traceparent: str
    semantic_dedup_key: str | None
    tool_id: str
    structural_schema_hash: str
    binding_hash: str
    reversibility_class: ReversibilityClass
    sink_class: SinkClass
    taint_sources_in: tuple[str, ...]
    taint_sources_out: tuple[str, ...]
    cloaked_args_json: str
    cloaked_result_json: str | None
    hydrated_payload_hash: str | None
    pre_snapshot_ref: str | None
    pre_checksum: str | None
    post_checksum: str | None
    status: WalStatus
    prev_hash: str
    entry_hash: str
    entry_signature: bytes
