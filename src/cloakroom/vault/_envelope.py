"""Wrap vault data keys and encrypt portable recovery backups."""

from __future__ import annotations

from secrets import token_bytes

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from cloakroom.errors import VaultError

_KEY_BYTES = 32
_NONCE_BYTES = 12
_SALT_BYTES = 16
_WRAPPED_SIZE = _NONCE_BYTES + 2 * _KEY_BYTES + 16
_BACKUP_FORMAT = b"Cloakroom vault backup\x00\x01"


def wrap(master: bytes, material: bytes, context: bytes) -> bytes:
    nonce = token_bytes(_NONCE_BYTES)
    return nonce + AESGCM(master).encrypt(nonce, material, context)


def unwrap(master: bytes, wrapped: bytes, context: bytes) -> bytes:
    if type(wrapped) is not bytes or len(wrapped) != _WRAPPED_SIZE:
        raise VaultError() from None
    try:
        return AESGCM(master).decrypt(wrapped[:_NONCE_BYTES], wrapped[_NONCE_BYTES:], context)
    except (InvalidTag, ValueError):
        raise VaultError() from None


def encrypt_backup(payload: bytes, passphrase: str) -> bytes:
    if type(passphrase) is not str or not passphrase.strip() or len(passphrase) > 1024:
        raise VaultError() from None
    salt, nonce = token_bytes(_SALT_BYTES), token_bytes(_NONCE_BYTES)
    header = _BACKUP_FORMAT + salt + nonce
    try:
        key = Argon2id(
            salt=salt, length=_KEY_BYTES, iterations=3, lanes=4, memory_cost=65_536
        ).derive(passphrase.encode("utf-8"))
        return header + AESGCM(key).encrypt(nonce, payload, header)
    except Exception:
        pass
    raise VaultError() from None
