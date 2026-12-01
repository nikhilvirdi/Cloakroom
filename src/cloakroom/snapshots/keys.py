"""Snapshot encryption key held in the operating system keychain."""

from __future__ import annotations

import os
import sys
from base64 import b64decode, b64encode
from importlib import import_module
from secrets import token_bytes
from threading import Lock
from typing import Protocol, cast

from cloakroom.errors import SnapshotError

_SERVICE = "cloakroom.snapshots.key"
_USERNAME = "default"
KEY_BYTES = 32


class _Keychain(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...
    def set_password(self, service: str, username: str, password: str) -> None: ...


def _get_keychain_backend() -> _Keychain:
    if any(name.upper().startswith("KEYRING_PROPERTY_") for name in os.environ):
        raise SnapshotError() from None
    match sys.platform:
        case "win32":
            module, name = "keyring.backends.Windows", "WinVaultKeyring"
        case "darwin":
            if os.environ.get("KEYCHAIN_PATH"):
                raise SnapshotError() from None
            module, name = "keyring.backends.macOS", "Keyring"
        case "linux":
            module, name = "keyring.backends.SecretService", "Keyring"
        case _:
            raise SnapshotError() from None
    return cast(_Keychain, getattr(import_module(module), name)())


_KEY_LOCK = Lock()


def load_or_create_key() -> bytes:
    """Return the 256-bit snapshot key, enrolling one on first use."""
    with _KEY_LOCK:
        try:
            keychain = _get_keychain_backend()
            stored = keychain.get_password(_SERVICE, _USERNAME)
            if stored is None:
                encoded = b64encode(token_bytes(KEY_BYTES)).decode("ascii")
                keychain.set_password(_SERVICE, _USERNAME, encoded)
                stored = keychain.get_password(_SERVICE, _USERNAME)
                if stored != encoded:
                    raise SnapshotError() from None
            key = b64decode(stored, validate=True)
            if len(key) == KEY_BYTES:
                return key
        except Exception:
            pass
        raise SnapshotError() from None
