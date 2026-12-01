"""Snapshot operations over private, resolved R2 targets."""

from __future__ import annotations

from typing import Protocol

from cloakroom.ports.execution import SnapshotTarget
from cloakroom.ports.types import RollbackReport, SnapshotReceipt, WalEntry


class SnapshotPort(Protocol):
    """Capture and restore pre-state without access to downstream arguments."""

    def capture_pre_state(self, target: SnapshotTarget) -> SnapshotReceipt:
        """Capture pre-state and bind its receipt to the target's call and payload hash."""
        ...

    def compute_post_checksum(self, target: SnapshotTarget) -> str:
        """Return the SHA-256 checksum for the same target after execution."""
        ...

    def verify_and_restore_lifo(self, entries: list[WalEntry]) -> RollbackReport:
        """Restore in reverse order only when current state matches the recorded writes."""
        ...

    def expire_snapshots(self) -> int:
        """Expire and clean up old snapshots past retention policy."""
        ...
