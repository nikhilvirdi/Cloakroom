"""Per-server credential lookup in the operating system keychain."""

from __future__ import annotations

import os
import sys
from importlib import import_module
from typing import Protocol, cast

from cloakroom.errors import GatewayError

SERVICE_PREFIX = "cloakroom.server."


class _Keychain(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...


def _backend() -> _Keychain:
    if any(name.upper().startswith("KEYRING_PROPERTY_") for name in os.environ):
        raise GatewayError() from None
    match sys.platform:
        case "win32":
            module, name = "keyring.backends.Windows", "WinVaultKeyring"
        case "darwin":
            if os.environ.get("KEYCHAIN_PATH"):
                raise GatewayError() from None
            module, name = "keyring.backends.macOS", "Keyring"
        case "linux":
            module, name = "keyring.backends.SecretService", "Keyring"
        case _:
            raise GatewayError() from None
    return cast(_Keychain, getattr(import_module(module), name)())


def keychain_lookup(server_id: str, name: str) -> str | None:
    """Fetch one secret for one server, only at the moment that server is spawned."""
    try:
        return _backend().get_password(SERVICE_PREFIX + server_id, name)
    except Exception:
        raise GatewayError() from None
