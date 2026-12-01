"""Hexagonal port interfaces for the CloakKernel execution pipeline."""

from __future__ import annotations

from cloakroom.ports.dispatcher import DispatcherPort
from cloakroom.ports.execution import (
    ApprovalChallenge,
    ApprovalDecision,
    DispatchAuthorization,
    DispatchRequest,
    PreparedCall,
    SnapshotAuthorization,
    SnapshotTarget,
    ToolRequest,
)
from cloakroom.ports.handles import format_handle
from cloakroom.ports.ledger import DispatchOutcome, LedgerPort, ReservationResult, ReservationStatus
from cloakroom.ports.payload import CanonicalPayload
from cloakroom.ports.policy import PolicyPort
from cloakroom.ports.registry import RegistryPort
from cloakroom.ports.snapshots import SnapshotPort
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
    RequestId,
    ReversibilityClass,
    RollbackReport,
    SinkClass,
    SnapshotReceipt,
    TaintSource,
    ToolBinding,
    VaultRevision,
    WalEntry,
    WalStatus,
)
from cloakroom.ports.vault import (
    HydrationAuthority,
    HydratorPort,
    RestrictedHydrationPort,
    VaultAllocationPlan,
    VaultPort,
)

__all__ = [
    "ApprovalChallenge",
    "ApprovalDecision",
    "CanonicalPayload",
    "Confidentiality",
    "DeclassificationGrant",
    "DispatchAuthorization",
    "DispatchOutcome",
    "DispatchRequest",
    "DispatcherPort",
    "HandleMetadata",
    "HydratedPreview",
    "HydrationAuthority",
    "HydratorPort",
    "Integrity",
    "LedgerPort",
    "PinStatus",
    "PinVerificationResult",
    "PolicyAction",
    "PolicyDecision",
    "PolicyPort",
    "PreparedCall",
    "RegistryPort",
    "RequestId",
    "ReservationResult",
    "ReservationStatus",
    "RestrictedHydrationPort",
    "ReversibilityClass",
    "RollbackReport",
    "SinkClass",
    "SnapshotAuthorization",
    "SnapshotPort",
    "SnapshotReceipt",
    "SnapshotTarget",
    "TaintSource",
    "ToolBinding",
    "ToolRequest",
    "VaultAllocationPlan",
    "VaultPort",
    "VaultRevision",
    "WalEntry",
    "WalStatus",
    "format_handle",
]
