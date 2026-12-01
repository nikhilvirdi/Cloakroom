"""Ledger port protocol for append-only WAL with signing and recovery."""

from __future__ import annotations

from typing import Any, Protocol

from cloakroom.ports.types import WalEntry, WalStatus


class LedgerPort(Protocol):
    """Port for append-only signed ledger with crash recovery."""

    def check_inflight_retry(self, session_id: str, jsonrpc_req_id: str) -> WalEntry | None:
        """Check for in-flight retry by JSON-RPC request ID.

        Only applies to mutating classes R2-R4; R0 always returns None.

        Args:
            session_id: Session identifier
            jsonrpc_req_id: JSON-RPC request ID

        Returns:
            Existing WalEntry if found, None otherwise
        """
        ...

    def check_post_commit_duplicate(self, semantic_dedup_key: str) -> WalEntry | None:
        """Check for post-commit duplicate by semantic dedup key.

        Args:
            semantic_dedup_key: Semantic deduplication key

        Returns:
            Committed WalEntry if duplicate found, None otherwise
        """
        ...

    def append_transition(self, draft: dict[str, Any]) -> WalEntry:
        """Append new entry with monotonic seq_no and hash chain.

        Args:
            draft: Entry draft dictionary with required fields

        Returns:
            Signed WalEntry with seq_no, hash chain, and signature

        Raises:
            LedgerError: If draft is invalid or durability flush fails
        """
        ...

    def transition_status(self, entry_id: str, new_status: WalStatus, **fields: Any) -> WalEntry:
        """Transition entry status with optional field updates.

        Args:
            entry_id: Entry identifier
            new_status: Target WalStatus
            **fields: Optional field updates (e.g., cloaked_result_json)

        Returns:
            Updated WalEntry with new signature

        Raises:
            LedgerError: If transition is invalid or entry not found
        """
        ...

    def recover_on_startup(self) -> list[WalEntry]:
        """Recover uncertain states on daemon startup.

        Transitions:
        - DISPATCHED → UNCERTAIN (never auto-retry)
        - Expired AWAITING_APPROVAL → DENIED

        Returns:
            List of recovered entries requiring operator attention
        """
        ...

    def verify_chain(self) -> tuple[bool, str | None]:
        """Verify complete ledger hash chain and signatures.

        Returns:
            Tuple of (is_valid, error_message)
        """
        ...

    def get_trusted_contacts(self) -> frozenset[str]:
        """Retrieve user-promoted trusted contact addresses.

        Returns:
            Frozen set of trusted contact identifiers
        """
        ...

    def promote_trusted_contact(self, address: str, approver: str) -> None:
        """Promote contact to trusted status (user action only).

        Args:
            address: Contact address to promote
            approver: User identity performing promotion

        Raises:
            LedgerError: If address is invalid or already trusted
        """
        ...
