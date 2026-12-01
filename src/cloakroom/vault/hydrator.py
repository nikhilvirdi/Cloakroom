"""Sole-decrypt hydration gate with constant-time hash verification.

This module is the ONLY component permitted to call vault decryption primitives.
Import boundaries enforced by .importlinter to maintain sole-decrypt invariant.

A-02: Implements HydratorPort from ports/vault.py
"""

from __future__ import annotations

from hashlib import sha256
from hmac import compare_digest
from typing import Any

from cloakroom.canonical import canonical_object
from cloakroom.errors import VaultError


class Hydrator:
    """
    Sole-decrypt hydration gate implementing HydratorPort protocol.
    
    Security guarantees:
    1. Only this module calls vault decryption methods
    2. Constant-time hash comparison prevents oracle attacks
    3. Session-bound handle validation before decryption
    4. Fail-closed on any verification failure
    """

    def __init__(self, vault_storage: Any) -> None:
        """
        Initialize hydrator with vault storage backend.
        
        Args:
            vault_storage: VaultStorage instance with decrypt capability
        """
        self._storage = vault_storage

    def hydrate_verified(
        self, session_id: str, cloaked_args: dict[str, Any], expected_hydrated_hash: str
    ) -> dict[str, Any]:
        """
        Hydrate cloaked arguments after hash verification.
        
        Process:
        1. Validate all handles are session-issued (via storage)
        2. Decrypt handles to original values
        3. Compute SHA-256(canonical_json(hydrated_args))
        4. Constant-time compare against expected hash
        5. Return hydrated args or fail-closed
        
        Args:
            session_id: Session identifier for handle validation
            cloaked_args: Arguments containing vault handles [TYPE_N]
            expected_hydrated_hash: SHA-256 hash from ledger entry
        
        Returns:
            Hydrated arguments with handles replaced by original values
        
        Raises:
            VaultError: If hash mismatch, handle invalid, or decryption fails
        """
        if not isinstance(session_id, str) or not session_id:
            raise VaultError()
        
        if not isinstance(expected_hydrated_hash, str) or len(expected_hydrated_hash) != 64:
            raise VaultError()
        
        try:
            # Step 1: Collect all handle tokens from cloaked_args
            handle_tokens = self._extract_handles(cloaked_args)
            
            # Step 2: Validate handles are session-issued (existence check)
            # This calls validate_session_handles which raises uniform UNKNOWN_HANDLE
            handle_metadata = self._storage.validate_session_handles(session_id, handle_tokens)
            
            # Step 3: Decrypt handles to get original values
            # This is the SOLE call site for vault decryption
            hydrated_args = self._decrypt_handles(cloaked_args, handle_metadata)
            
            # Step 4: Compute actual hash of hydrated payload
            canonical_bytes = canonical_object(hydrated_args)
            actual_hash = sha256(canonical_bytes).hexdigest()
            
            # Step 5: Constant-time comparison (prevents timing oracle)
            if not compare_digest(actual_hash, expected_hydrated_hash):
                # Hash mismatch: either tampering or wrong expected value
                # Fail closed without leaking which hash mismatched
                raise VaultError()
            
            # Success: return hydrated arguments
            return hydrated_args
            
        except VaultError:
            # Re-raise vault errors (uniform UNKNOWN_HANDLE, hash mismatch, etc.)
            raise
        except Exception as e:
            # Any unexpected error: fail closed
            raise VaultError() from None

    def _extract_handles(self, payload: Any) -> list[str]:
        """
        Extract all handle-shaped tokens [TYPE_N] from nested payload.
        
        Args:
            payload: Arbitrary nested structure
        
        Returns:
            List of unique handle tokens found
        """
        import re
        
        # Pattern matching vault handle format: [TYPE_N]
        HANDLE_PATTERN = re.compile(r'\[([A-Z_]+)_(\d+)\]')
        
        handles: set[str] = set()
        
        def _walk(node: Any) -> None:
            if isinstance(node, str):
                # Find all handle-shaped tokens in string
                for match in HANDLE_PATTERN.finditer(node):
                    handles.add(match.group(0))
            elif isinstance(node, dict):
                for value in node.values():
                    _walk(value)
            elif isinstance(node, list):
                for item in node:
                    _walk(item)
            # Scalars (int, bool, None) ignored
        
        _walk(payload)
        return sorted(handles)  # Deterministic ordering

    def _decrypt_handles(
        self, cloaked_args: dict[str, Any], handle_metadata: list[Any]
    ) -> dict[str, Any]:
        """
        Recursively decrypt handles in cloaked_args.
        
        Args:
            cloaked_args: Cloaked arguments with handles
            handle_metadata: Validated handle metadata with decrypt capability
        
        Returns:
            Hydrated arguments with handles replaced by original values
        """
        # Build lookup map: handle_token -> decrypted_value
        handle_map: dict[str, Any] = {}
        for meta in handle_metadata:
            # This calls the SOLE decrypt method in storage
            decrypted_value = self._storage.decrypt_handle(meta)
            handle_map[meta.handle_token] = decrypted_value
        
        # Recursively replace handles
        def _hydrate(node: Any) -> Any:
            if isinstance(node, str):
                # Check if entire string is a handle
                if node in handle_map:
                    return handle_map[node]
                # TODO: Handle embedded handles within strings if needed
                return node
            elif isinstance(node, dict):
                return {key: _hydrate(value) for key, value in node.items()}
            elif isinstance(node, list):
                return [_hydrate(item) for item in node]
            else:
                return node
        
        return _hydrate(cloaked_args)


def create_hydrator(vault_storage: Any) -> Hydrator:
    """
    Factory function to create Hydrator instance.
    
    Args:
        vault_storage: VaultStorage instance
    
    Returns:
        Hydrator instance implementing HydratorPort
    """
    return Hydrator(vault_storage)
