"""Hexagonal port interfaces for CloakKernel v2.1.

This package contains frozen protocol definitions that establish the
boundary contracts between feature modules. All protocols are read-only
after C-00 integration gate.
"""

from __future__ import annotations

from cloakroom.ports.dispatcher import DispatcherPort
from cloakroom.ports.handles import format_handle
from cloakroom.ports.ledger import LedgerPort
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
    ReversibilityClass,
    RollbackReport,
    SinkClass,
    SnapshotReceipt,
    TaintSource,
    ToolBinding,
    WalEntry,
    WalStatus,
)
from cloakroom.ports.vault import HydratorPort, VaultPort

__all__ = [
    "Confidentiality",
    "DeclassificationGrant",
    "DispatcherPort",
    "HandleMetadata",
    "HydratedPreview",
    "HydratorPort",
    "Integrity",
    "LedgerPort",
    "PinStatus",
    "PinVerificationResult",
    "PolicyAction",
    "PolicyDecision",
    "PolicyPort",
    "RegistryPort",
    "ReversibilityClass",
    "RollbackReport",
    "SinkClass",
    "SnapshotPort",
    "SnapshotReceipt",
    "TaintSource",
    "ToolBinding",
    "VaultPort",
    "WalEntry",
    "WalStatus",
    "format_handle",
]
