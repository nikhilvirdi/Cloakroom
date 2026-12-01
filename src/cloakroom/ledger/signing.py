"""Ledger signing key management and chain verification using Ed25519."""

from __future__ import annotations

import hashlib
import json
from base64 import b64decode, b64encode
from pathlib import Path

from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from cloakroom.errors import LedgerError

# Distinct keychain service name from Vault MK
_LEDGER_KEYCHAIN_SERVICE = "cloakroom.ledger.signing_key"
_LEDGER_KEYCHAIN_USERNAME = "default"

# Fallback file for headless/CI environments (mirror vault _keychain.py patterns)
_FALLBACK_KEY_FILE = ".cloak_ledger_signing_key"


def _get_keychain_backend() -> Any:
    """Get platform keychain backend (mirror vault/_keychain.py pattern)."""
    try:
        import keyring

        return keyring
    except ImportError:
        return None


def _get_fallback_key_path() -> Path:
    """Get fallback key file path in ~/.cloak/."""
    from cloakroom.vault._owner import _profile_directory

    return _profile_directory() / _FALLBACK_KEY_FILE


def _load_or_create_signing_key() -> Ed25519PrivateKey:
    """Load existing signing key from keychain or fallback, or create new one.

    Returns:
        Ed25519 private key for ledger signing

    Raises:
        LedgerError: If keychain access fails critically
    """
    keychain = _get_keychain_backend()

    # Try keychain first
    if keychain is not None:
        try:
            stored = keychain.get_password(_LEDGER_KEYCHAIN_SERVICE, _LEDGER_KEYCHAIN_USERNAME)
            if stored is not None:
                key_bytes = b64decode(stored)
                return Ed25519PrivateKey.from_private_bytes(key_bytes)
        except Exception:
            pass  # Fall through to fallback

    # Try fallback file
    fallback_path = _get_fallback_key_path()
    if fallback_path.exists():
        try:
            key_bytes = b64decode(fallback_path.read_text().strip())
            return Ed25519PrivateKey.from_private_bytes(key_bytes)
        except Exception as e:
            raise LedgerError() from e

    # Generate new key
    private_key = Ed25519PrivateKey.generate()
    key_b64 = b64encode(private_key.private_bytes_raw()).decode("ascii")

    # Store in keychain if available
    if keychain is not None:
        try:
            keychain.set_password(_LEDGER_KEYCHAIN_SERVICE, _LEDGER_KEYCHAIN_USERNAME, key_b64)
            return private_key
        except Exception:
            pass  # Fall through to fallback file

    # Store in fallback file
    try:
        fallback_path.parent.mkdir(parents=True, exist_ok=True)
        fallback_path.write_text(key_b64)
        fallback_path.chmod(0o600)
    except Exception as e:
        raise LedgerError() from e

    return private_key


# Module-level key instance (lazy-loaded)
_SIGNING_KEY: Ed25519PrivateKey | None = None


def _get_signing_key() -> Ed25519PrivateKey:
    """Get or initialize the signing key."""
    global _SIGNING_KEY
    if _SIGNING_KEY is None:
        _SIGNING_KEY = _load_or_create_signing_key()
    return _SIGNING_KEY


def compute_entry_hash(
    seq_no: int,
    entry_id: str,
    session_id: str,
    tx_id: str,
    jsonrpc_req_id: str,
    tool_id: str,
    status: str,
    prev_hash: str,
) -> str:
    """Compute deterministic hash for a WAL entry.

    Args:
        seq_no: Sequence number
        entry_id: Entry identifier
        session_id: Session identifier
        tx_id: Transaction identifier
        jsonrpc_req_id: JSON-RPC request ID
        tool_id: Tool identifier
        status: Entry status
        prev_hash: Previous entry hash

    Returns:
        SHA-256 hex digest
    """
    # Build canonical representation for hashing
    data = {
        "seq_no": seq_no,
        "entry_id": entry_id,
        "session_id": session_id,
        "tx_id": tx_id,
        "jsonrpc_req_id": jsonrpc_req_id,
        "tool_id": tool_id,
        "status": status,
        "prev_hash": prev_hash,
    }
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def sign_entry(entry_hash: str) -> bytes:
    """Sign an entry hash with the ledger signing key.

    Args:
        entry_hash: Hex-encoded SHA-256 hash of entry

    Returns:
        Ed25519 signature bytes
    """
    key = _get_signing_key()
    return key.sign(entry_hash.encode("utf-8"))


def verify_signature(entry_hash: str, signature: bytes) -> bool:
    """Verify an entry signature.

    Args:
        entry_hash: Hex-encoded SHA-256 hash of entry
        signature: Ed25519 signature bytes

    Returns:
        True if signature is valid, False otherwise
    """
    try:
        key = _get_signing_key()
        public_key = key.public_key()
        public_key.verify(signature, entry_hash.encode("utf-8"))
        return True
    except Exception:
        return False


def verify_chain(entries: list[dict[str, Any]]) -> tuple[bool, str | None]:
    """Verify complete ledger hash chain and signatures.

    Args:
        entries: List of entry dicts ordered by seq_no

    Returns:
        Tuple of (is_valid, error_message)
    """
    if not entries:
        return True, None

    prev_hash = "0" * 64  # Genesis prev_hash

    for entry in entries:
        # Recompute entry_hash
        expected_hash = compute_entry_hash(
            seq_no=entry["seq_no"],
            entry_id=entry["entry_id"],
            session_id=entry["session_id"],
            tx_id=entry["tx_id"],
            jsonrpc_req_id=entry["jsonrpc_req_id"],
            tool_id=entry["tool_id"],
            status=entry["status"],
            prev_hash=entry["prev_hash"],
        )

        # Check hash chain
        if entry["prev_hash"] != prev_hash:
            return False, f"Chain broken at seq_no {entry['seq_no']}: prev_hash mismatch"

        if entry["entry_hash"] != expected_hash:
            return False, f"Chain broken at seq_no {entry['seq_no']}: entry_hash mismatch"

        # Verify signature
        if not verify_signature(entry["entry_hash"], entry["entry_signature"]):
            return False, f"Chain broken at seq_no {entry['seq_no']}: signature verification failed"

        prev_hash = entry["entry_hash"]

    return True, None
