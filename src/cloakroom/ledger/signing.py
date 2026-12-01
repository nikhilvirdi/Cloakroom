"""Ledger signing key management and chain verification using Ed25519."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from base64 import b64decode, b64encode
from collections.abc import Mapping
from importlib import import_module
from threading import Lock
from typing import Any, Protocol, cast

from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
)

from cloakroom.errors import LedgerError

# Distinct keychain service name from Vault MK
_LEDGER_KEYCHAIN_SERVICE = "cloakroom.ledger.signing_key"
_LEDGER_KEYCHAIN_USERNAME = "default"


class _Keychain(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...
    def set_password(self, service: str, username: str, password: str) -> None: ...


def _get_keychain_backend() -> _Keychain:
    if any(name.upper().startswith("KEYRING_PROPERTY_") for name in os.environ):
        raise LedgerError() from None
    match sys.platform:
        case "win32":
            module, name = "keyring.backends.Windows", "WinVaultKeyring"
        case "darwin":
            if os.environ.get("KEYCHAIN_PATH"):
                raise LedgerError() from None
            module, name = "keyring.backends.macOS", "Keyring"
        case "linux":
            module, name = "keyring.backends.SecretService", "Keyring"
        case _:
            raise LedgerError() from None
    return cast(_Keychain, getattr(import_module(module), name)())


_SIGNING_KEY: Ed25519PrivateKey | None = None
_KEY_LOCK = Lock()


def _get_signing_key(*, create: bool) -> Ed25519PrivateKey:
    global _SIGNING_KEY
    with _KEY_LOCK:
        if _SIGNING_KEY is not None:
            return _SIGNING_KEY
        try:
            keychain = _get_keychain_backend()
            stored = keychain.get_password(_LEDGER_KEYCHAIN_SERVICE, _LEDGER_KEYCHAIN_USERNAME)
            if stored is None and create:
                candidate = Ed25519PrivateKey.generate()
                encoded = b64encode(candidate.private_bytes_raw()).decode("ascii")
                keychain.set_password(_LEDGER_KEYCHAIN_SERVICE, _LEDGER_KEYCHAIN_USERNAME, encoded)
                stored = keychain.get_password(_LEDGER_KEYCHAIN_SERVICE, _LEDGER_KEYCHAIN_USERNAME)
                if stored != encoded:
                    raise LedgerError() from None
            if stored is not None:
                _SIGNING_KEY = Ed25519PrivateKey.from_private_bytes(
                    b64decode(stored, validate=True)
                )
                return _SIGNING_KEY
        except Exception:
            pass
        raise LedgerError() from None


def public_key_id() -> str:
    """A short, non-secret identifier of the ledger's public signing key."""
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

    raw = _get_signing_key(create=False).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return hashlib.sha256(raw).hexdigest()[:16]


def compute_entry_hash(entry: Mapping[str, object]) -> str:
    """Authenticate every persisted field except the hash and its signature."""
    fields = {
        name: value
        for name, value in entry.items()
        if name not in {"entry_hash", "entry_signature"}
        and not (name == "execution_json" and value is None)
    }
    canonical = json.dumps(fields, allow_nan=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def sign_entry(entry_hash: str, *, create_key: bool = True) -> bytes:
    """Sign an entry hash with the ledger signing key.

    Args:
        entry_hash: Hex-encoded SHA-256 hash of entry
        create_key: Whether an empty ledger can enroll a signing key

    Returns:
        Ed25519 signature bytes
    """
    key = _get_signing_key(create=create_key)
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
        key = _get_signing_key(create=False)
        public_key = key.public_key()
        public_key.verify(signature, entry_hash.encode("utf-8"))
        return True
    except Exception:
        return False


def verify_chain(
    entries: list[dict[str, Any]], *, start_seq: int = 1, prev_hash: str = "0" * 64
) -> tuple[bool, str | None]:
    """Verify a ledger hash chain and signatures.

    By default ``entries`` is the complete ledger from the genesis entry. To verify only a
    tail, pass the first entry's expected ``start_seq`` and the previous entry's hash.

    Args:
        entries: List of entry dicts ordered by seq_no
        start_seq: Expected seq_no of the first entry
        prev_hash: Expected prev_hash of the first entry (the genesis value by default)

    Returns:
        Tuple of (is_valid, error_message)
    """
    if not entries:
        return True, None

    for seq_no, entry in enumerate(entries, start=start_seq):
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
