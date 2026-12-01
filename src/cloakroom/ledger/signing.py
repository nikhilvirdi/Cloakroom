"""Ledger signing key management and chain verification using Ed25519."""

from __future__ import annotations

import hashlib
import json
from base64 import b64decode, b64encode
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from cloakroom.configuration.paths import RuntimePaths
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
    return RuntimePaths().root / _FALLBACK_KEY_FILE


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


def compute_entry_hash(entry: Mapping[str, object]) -> str:
    """Authenticate every persisted field except the hash and its signature."""
    fields = {
        name: value
        for name, value in entry.items()
        if name not in {"entry_hash", "entry_signature"}
    }
    canonical = json.dumps(fields, allow_nan=False, sort_keys=True, separators=(",", ":"))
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

    for seq_no, entry in enumerate(entries, start=1):
        if entry["seq_no"] != seq_no:
            return False, "Ledger sequence has a gap"
        expected_hash = compute_entry_hash(entry)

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
