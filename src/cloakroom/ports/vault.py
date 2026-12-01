"""Vault port protocols for handle issuance and sole-decrypt hydration."""

from __future__ import annotations

from typing import Any, Protocol

from cloakroom.ports.types import HandleMetadata, HydratedPreview


class VaultPort(Protocol):
    """Port for vault handle issuance and verification."""

    def validate_session_handles(self, session_id: str, tokens: list[str]) -> list[HandleMetadata]:
        """Validate handle tokens are issued for this session.

        Args:
            session_id: Session identifier
            tokens: Handle tokens to validate

        Returns:
            HandleMetadata for each valid token

        Raises:
            VaultError: With uniform UNKNOWN_HANDLE for invalid/unissued tokens
        """
        ...

    def register_issued_handle(self, session_id: str, meta: HandleMetadata) -> None:
        """Register a newly issued handle for session validation.

        Args:
            session_id: Session identifier
            meta: Handle metadata including token and origin
        """
        ...

    def compute_hydrated_hash_and_preview(
        self, session_id: str, cloaked_args: dict[str, Any]
    ) -> HydratedPreview:
        """Compute tamper-evident hash and plain-text preview.

        Args:
            session_id: Session identifier
            cloaked_args: Cloaked arguments containing handles

        Returns:
            HydratedPreview with SHA-256 hash and escaped preview

        Raises:
            VaultError: If any handle is invalid for this session
        """
        ...

    # decrypt() is intentionally omitted from public ports;
    # HydratorPort is the sole caller.


class HydratorPort(Protocol):
    """Port for sole-decrypt hydration with hash verification.

    This is the only component permitted to call vault decryption.
    Import boundaries enforced by .importlinter.
    """

    def hydrate_verified(
        self, session_id: str, cloaked_args: dict[str, Any], expected_hydrated_hash: str
    ) -> dict[str, Any]:
        """Hydrate cloaked arguments after hash verification.

        Args:
            session_id: Session identifier
            cloaked_args: Arguments containing vault handles
            expected_hydrated_hash: Expected SHA-256 hash from ledger

        Returns:
            Hydrated arguments with handles replaced by original values

        Raises:
            VaultError: If hash mismatch or handle validation fails
        """
        ...
