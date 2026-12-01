"""Shared data structures for CloakKernel v2.1 hexagonal ports."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import IntEnum, StrEnum
from types import MappingProxyType
from typing import Literal, TypeAlias

from cloakroom.errors import (
    CloakroomError,
    LedgerError,
    PolicyError,
    RegistryError,
    SnapshotError,
    VaultError,
)
from cloakroom.ports._private import _OpaqueRecord
from cloakroom.ports.payload import CanonicalPayload, is_sha256

Entity = Literal[
    "PERSON",
    "ORG",
    "EMAIL",
    "PHONE",
    "ACCT",
    "GOVID",
    "MED_ID",
    "ADDR",
    "SECRET",
    "AMOUNT",
    "DATE",
    "QUANTITY",
]

RequestId: TypeAlias = str | int
VaultRevision: TypeAlias = tuple[str, int]


def _strings(*values: object) -> bool:
    return all(type(value) is str for value in values)


def _optional_strings(*values: object) -> bool:
    return all(value is None or type(value) is str for value in values)


def _string_tuple(values: tuple[str, ...], error: type[CloakroomError]) -> tuple[str, ...]:
    if type(values) not in (tuple, list):
        raise error() from None
    snapshot = tuple(values)
    if not _strings(*snapshot):
        raise error() from None
    return snapshot


def _utc_timestamp(value: datetime) -> datetime:
    if type(value) is datetime and value.tzinfo is not None:
        try:
            offset = value.utcoffset()
            if offset is not None:
                return value.replace(tzinfo=UTC) - offset
        except Exception:
            pass
    raise PolicyError() from None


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

    RESERVED = "RESERVED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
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


@dataclass(frozen=True, slots=True, init=False, repr=False)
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
    inverse_arg_map: Mapping[str, str] = field(default_factory=dict, repr=False)
    reconcile_probe: str | None = None
    content_policy: Literal["withhold_non_text", "allow_media"] = "withhold_non_text"
    dynamic_description_patterns: tuple[str, ...] = ()

    def __init__(
        self,
        server_id: str,
        tool_name: str,
        r_class: ReversibilityClass = ReversibilityClass.R4,
        sink_class: SinkClass = SinkClass.OPEN_WORLD,
        egress_fields: tuple[str, ...] = (),
        snapshot_kind: Literal["none", "fs", "sqlite"] = "none",
        snapshot_target: str | None = None,
        quiescence_model: Literal["coordinated", "between_calls", "unsafe"] = "unsafe",
        sandboxed_scratch: bool = False,
        inverse_tool: str | None = None,
        inverse_arg_map: Mapping[str, str] | None = None,
        reconcile_probe: str | None = None,
        content_policy: Literal["withhold_non_text", "allow_media"] = "withhold_non_text",
        dynamic_description_patterns: tuple[str, ...] = (),
    ) -> None:
        if (
            hasattr(self, "server_id")
            or not _strings(server_id, tool_name, snapshot_kind, quiescence_model, content_policy)
            or not _optional_strings(snapshot_target, inverse_tool, reconcile_probe)
            or snapshot_kind not in ("none", "fs", "sqlite")
            or quiescence_model not in ("coordinated", "between_calls", "unsafe")
            or content_policy not in ("withhold_non_text", "allow_media")
            or type(r_class) is not ReversibilityClass
            or type(sink_class) is not SinkClass
            or type(sandboxed_scratch) is not bool
            or (inverse_arg_map is not None and not isinstance(inverse_arg_map, Mapping))
        ):
            raise RegistryError() from None
        try:
            inverse_args = dict(inverse_arg_map) if inverse_arg_map is not None else {}
        except Exception:
            raise RegistryError() from None
        if any(not _strings(key, value) for key, value in inverse_args.items()):
            raise RegistryError() from None
        selectors = _string_tuple(egress_fields, RegistryError)
        patterns = _string_tuple(dynamic_description_patterns, RegistryError)
        object.__setattr__(self, "server_id", server_id)
        object.__setattr__(self, "tool_name", tool_name)
        object.__setattr__(self, "r_class", r_class)
        object.__setattr__(self, "sink_class", sink_class)
        object.__setattr__(self, "egress_fields", selectors)
        object.__setattr__(self, "snapshot_kind", snapshot_kind)
        object.__setattr__(self, "snapshot_target", snapshot_target)
        object.__setattr__(self, "quiescence_model", quiescence_model)
        object.__setattr__(self, "sandboxed_scratch", sandboxed_scratch)
        object.__setattr__(self, "inverse_tool", inverse_tool)
        object.__setattr__(self, "inverse_arg_map", MappingProxyType(inverse_args))
        object.__setattr__(self, "reconcile_probe", reconcile_probe)
        object.__setattr__(self, "content_policy", content_policy)
        object.__setattr__(self, "dynamic_description_patterns", patterns)

    def __setstate__(self, state: object) -> None:
        raise TypeError("Bindings require explicit reconstruction from pin records.")

    @property
    def pin_sha256(self) -> str:
        """Digest the same frozen binding record used for pin verification."""
        return CanonicalPayload(self.as_pin_record()).sha256

    def as_pin_record(self) -> dict[str, object]:
        """Project all binding fields into detached JSON values for pinning."""
        return {
            "server_id": self.server_id,
            "tool_name": self.tool_name,
            "r_class": self.r_class.value,
            "sink_class": self.sink_class.value,
            "egress_fields": list(self.egress_fields),
            "snapshot_kind": self.snapshot_kind,
            "snapshot_target": self.snapshot_target,
            "quiescence_model": self.quiescence_model,
            "sandboxed_scratch": self.sandboxed_scratch,
            "inverse_tool": self.inverse_tool,
            "inverse_arg_map": dict(self.inverse_arg_map),
            "reconcile_probe": self.reconcile_probe,
            "content_policy": self.content_policy,
            "dynamic_description_patterns": list(self.dynamic_description_patterns),
        }


@dataclass(frozen=True, slots=True)
class HandleMetadata:
    """Session-bound handle metadata for vault-issued tokens."""

    handle_token: str
    session_id: str
    entity_type: str
    confidentiality: Confidentiality
    integrity: Integrity
    origin_entry_id: str
    allowed_sinks: frozenset[SinkClass]

    def __post_init__(self) -> None:
        if (
            not _strings(self.handle_token, self.session_id, self.entity_type, self.origin_entry_id)
            or type(self.confidentiality) is not Confidentiality
            or type(self.integrity) is not Integrity
            or type(self.allowed_sinks) not in (set, frozenset)
        ):
            raise VaultError() from None
        sinks = frozenset(self.allowed_sinks)
        if any(type(value) is not SinkClass for value in sinks):
            raise VaultError() from None
        object.__setattr__(self, "allowed_sinks", sinks)


class HydratedPreview(_OpaqueRecord):
    """Private plain-text review of the exact payload for the local approver."""

    __slots__ = ("escaped_plain_text", "hydrated_payload_hash")

    hydrated_payload_hash: str  # SHA-256(canonical_json(hydrated_args))
    escaped_plain_text: str  # Strictly plain-text preview for Control Room

    def __init__(self, hydrated_payload_hash: str, escaped_plain_text: str) -> None:
        if (
            hasattr(self, "hydrated_payload_hash")
            or not is_sha256(hydrated_payload_hash)
            or type(escaped_plain_text) is not str
        ):
            raise VaultError() from None
        object.__setattr__(self, "hydrated_payload_hash", hydrated_payload_hash)
        object.__setattr__(self, "escaped_plain_text", escaped_plain_text)


@dataclass(frozen=True, slots=True)
class TaintSource:
    """Per-source taint tracking record."""

    source_id: str
    tool_id: str
    integrity: Integrity
    introduced_at: datetime
    dismissed_by_user: bool = False

    def __post_init__(self) -> None:
        if (
            not _strings(self.source_id, self.tool_id)
            or type(self.integrity) is not Integrity
            or type(self.dismissed_by_user) is not bool
        ):
            raise PolicyError() from None
        object.__setattr__(self, "introduced_at", _utc_timestamp(self.introduced_at))


class DeclassificationGrant(_OpaqueRecord):
    """Time-limited policy override with a private target and approver."""

    __slots__ = ("approved_by", "expires_at", "grant_id", "scope", "target_value")

    grant_id: str
    scope: Literal["single_action", "destination", "source"]
    target_value: str
    expires_at: datetime
    approved_by: str

    def __init__(
        self,
        grant_id: str,
        scope: Literal["single_action", "destination", "source"],
        target_value: str,
        expires_at: datetime,
        approved_by: str,
    ) -> None:
        if (
            hasattr(self, "grant_id")
            or not _strings(grant_id, scope, target_value, approved_by)
            or scope not in ("single_action", "destination", "source")
        ):
            raise PolicyError() from None
        expiry = _utc_timestamp(expires_at)
        object.__setattr__(self, "grant_id", grant_id)
        object.__setattr__(self, "scope", scope)
        object.__setattr__(self, "target_value", target_value)
        object.__setattr__(self, "expires_at", expiry)
        object.__setattr__(self, "approved_by", approved_by)


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    """Policy engine evaluation result."""

    action: PolicyAction
    reason_code: str
    taint_lineage: tuple[str, ...]
    destination_flags: tuple[str, ...] = ()  # e.g., "UNKNOWN_DOMAIN", "HOMOGLYPH_WARNING"

    def __post_init__(self) -> None:
        if type(self.action) is not PolicyAction or type(self.reason_code) is not str:
            raise PolicyError() from None
        object.__setattr__(self, "taint_lineage", _string_tuple(self.taint_lineage, PolicyError))
        object.__setattr__(
            self, "destination_flags", _string_tuple(self.destination_flags, PolicyError)
        )


class PinVerificationResult(_OpaqueRecord):
    """DriftWatch pin verification outcomes with a private description diff."""

    __slots__ = (
        "binding_hash",
        "description_diff",
        "severity_reasons",
        "status",
        "structural_schema_hash",
    )

    status: PinStatus
    structural_schema_hash: str
    binding_hash: str
    description_diff: str | None
    severity_reasons: tuple[str, ...]

    def __init__(
        self,
        status: PinStatus,
        structural_schema_hash: str,
        binding_hash: str,
        description_diff: str | None = None,
        severity_reasons: tuple[str, ...] = (),
    ) -> None:
        if (
            hasattr(self, "status")
            or type(status) is not PinStatus
            or not _strings(structural_schema_hash, binding_hash)
            or not _optional_strings(description_diff)
        ):
            raise RegistryError() from None
        reasons = _string_tuple(severity_reasons, RegistryError)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "structural_schema_hash", structural_schema_hash)
        object.__setattr__(self, "binding_hash", binding_hash)
        object.__setattr__(self, "description_diff", description_diff)
        object.__setattr__(self, "severity_reasons", reasons)


@dataclass(frozen=True, slots=True)
class SnapshotReceipt:
    """Pre-state snapshot receipt with an opaque storage reference."""

    pre_snapshot_ref: str = field(repr=False)
    pre_checksum: str
    snapshot_kind: Literal["fs", "sqlite"]
    entry_id: str | None = None
    hydrated_payload_hash: str | None = None

    def __post_init__(self) -> None:
        if (
            not _strings(self.pre_snapshot_ref, self.pre_checksum, self.snapshot_kind)
            or not _optional_strings(self.entry_id, self.hydrated_payload_hash)
            or self.snapshot_kind not in ("fs", "sqlite")
        ):
            raise SnapshotError() from None


class RollbackReport(_OpaqueRecord):
    """LIFO rollback verification report with a private conflict diff."""

    __slots__ = ("conflict_diff", "restored_entry_ids", "status", "synthetic_notice")

    status: Literal["COMPENSATED", "CONFLICT_STALE_STATE", "COMPENSATION_FAILED"]
    restored_entry_ids: tuple[str, ...]
    conflict_diff: str | None
    synthetic_notice: str | None

    def __init__(
        self,
        status: Literal["COMPENSATED", "CONFLICT_STALE_STATE", "COMPENSATION_FAILED"],
        restored_entry_ids: tuple[str, ...],
        conflict_diff: str | None = None,
        synthetic_notice: str | None = None,
    ) -> None:
        if (
            hasattr(self, "status")
            or type(status) is not str
            or status not in ("COMPENSATED", "CONFLICT_STALE_STATE", "COMPENSATION_FAILED")
            or not _optional_strings(conflict_diff, synthetic_notice)
        ):
            raise SnapshotError() from None
        entry_ids = _string_tuple(restored_entry_ids, SnapshotError)
        object.__setattr__(self, "status", status)
        object.__setattr__(self, "restored_entry_ids", entry_ids)
        object.__setattr__(self, "conflict_diff", conflict_diff)
        object.__setattr__(self, "synthetic_notice", synthetic_notice)


@dataclass(frozen=True, slots=True, repr=False)
class WalEntry:
    """Append-only ledger entry with hash chain."""

    seq_no: int
    entry_id: str
    session_id: str
    tx_id: str
    jsonrpc_req_id: RequestId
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

    def __post_init__(self) -> None:
        if (
            type(self.seq_no) is not int
            or type(self.jsonrpc_req_id) not in (str, int)
            or type(self.reversibility_class) is not ReversibilityClass
            or type(self.sink_class) is not SinkClass
            or type(self.status) is not WalStatus
            or not _strings(
                self.entry_id,
                self.session_id,
                self.tx_id,
                self.traceparent,
                self.tool_id,
                self.structural_schema_hash,
                self.binding_hash,
                self.cloaked_args_json,
                self.prev_hash,
                self.entry_hash,
            )
            or not _optional_strings(
                self.semantic_dedup_key,
                self.cloaked_result_json,
                self.hydrated_payload_hash,
                self.pre_snapshot_ref,
                self.pre_checksum,
                self.post_checksum,
            )
            or type(self.entry_signature) not in (bytes, bytearray)
        ):
            raise LedgerError() from None
        object.__setattr__(
            self, "taint_sources_in", _string_tuple(self.taint_sources_in, LedgerError)
        )
        object.__setattr__(
            self, "taint_sources_out", _string_tuple(self.taint_sources_out, LedgerError)
        )
        object.__setattr__(self, "entry_signature", bytes(self.entry_signature))
