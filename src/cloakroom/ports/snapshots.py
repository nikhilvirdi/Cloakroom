"""Snapshots port protocol for pre-state capture and LIFO rollback."""

from __future__ import annotations

from typing import Any, Protocol

from cloakroom.ports.types import RollbackReport, SnapshotReceipt, ToolBinding, WalEntry


class SnapshotPort(Protocol):
    """Port for filesystem and SQLite snapshot management."""

    def capture_pre_state(
        self, binding: ToolBinding, hydrated_args: dict[str, Any], entry_id: str
    ) -> SnapshotReceipt:
        """Capture pre-state snapshot for R2 tool calls.

        Supports:
        - fs: reflink copy or AES-256-GCM encrypted copy
        - sqlite: `.backup()` to isolated snapshot file

        Args:
            binding: Tool binding with snapshot configuration
            hydrated_args: Hydrated arguments to extract snapshot target
            entry_id: Ledger entry ID for snapshot reference

        Returns:
            SnapshotReceipt with reference and checksum

        Raises:
            SnapshotError: If snapshot capture fails or target not found
        """
        ...

    def compute_post_checksum(self, binding: ToolBinding, hydrated_args: dict[str, Any]) -> str:
        """Compute post-execution checksum for drift detection.

        Args:
            binding: Tool binding with snapshot configuration
            hydrated_args: Hydrated arguments to extract snapshot target

        Returns:
            Checksum string (SHA-256 or similar)

        Raises:
            SnapshotError: If checksum computation fails
        """
        ...

    def verify_and_restore_lifo(self, entries: list[WalEntry]) -> RollbackReport:
        """Verify and restore LIFO stack of snapshots.

        Pre-checks current state against post_checksum for each entry
        to detect external modifications (conflict detection).

        Args:
            entries: LIFO-ordered list of WalEntry to roll back

        Returns:
            RollbackReport with status and conflict details

        Raises:
            SnapshotError: If verification or restoration fails
        """
        ...

    def expire_snapshots(self) -> int:
        """Expire and clean up old snapshots past retention policy.

        Returns:
            Number of snapshots expired and removed
        """
        ...
