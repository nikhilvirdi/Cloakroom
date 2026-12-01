"""Isolate the vault, keychain, and ledger signing key from the developer's real profile."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from importlib import import_module
from pathlib import Path
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from cloakroom.ledger import signing
from cloakroom.vault import _keychain, storage


@contextmanager
def isolated_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Point the vault, keychain, and ledger key at throwaway locations for one test."""
    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / "vault")
    if sys.platform == "win32":
        prefix = f"cloakroom.test.{uuid4().hex}."
        monkeypatch.setattr(_keychain, "_SERVICE", prefix + "vault")
        monkeypatch.setattr(signing, "_LEDGER_KEYCHAIN_SERVICE", prefix + "ledger")
        monkeypatch.setattr(signing, "_SIGNING_KEY", None)
        credentials = import_module("win32cred")
        try:
            yield tmp_path
        finally:
            try:
                records = credentials.CredEnumerate(prefix + "*", 0)
            except import_module(
                "pywintypes"
            ).error:  # ERROR_NOT_FOUND: the test never touched the keychain
                records = ()
            for record in records:
                credentials.CredDelete(record["TargetName"], record["Type"], 0)
        return

    keys: dict[str, str] = {}

    class Keychain:
        def get_password(self, _service: str, username: str) -> str | None:
            return keys.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            keys[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del keys[username]

    monkeypatch.setattr(_keychain, "_native_backend", Keychain)
    monkeypatch.setattr(
        signing, "_SIGNING_KEY", Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
    )
    yield tmp_path
