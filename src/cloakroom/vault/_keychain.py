"""Native credential storage and a bounded, fail-closed keychain session."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from concurrent.futures import Future
from importlib import import_module
from pathlib import Path
from threading import Lock, Thread
from time import monotonic
from typing import BinaryIO, Protocol, cast

from cloakroom.errors import VaultError

_SERVICE = "cloakroom.vault.v1"
_KEYCHAIN_TIMEOUT = 5.0


class _Backend(Protocol):
    def get_password(self, service: str, username: str) -> str | None: ...
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def delete_password(self, service: str, username: str) -> None: ...


class _WindowsBackend:
    """Use one Windows Credential Manager target per versioned entry."""

    def get_password(self, service: str, username: str) -> str | None:
        credentials = import_module("win32cred")
        try:
            record = credentials.CredRead(
                service + ":" + username, credentials.CRED_TYPE_GENERIC, 0
            )
        except Exception as error:
            if getattr(error, "winerror", None) == 1168:
                return None
            raise
        if (
            record["UserName"] != username
            or record["Persist"] != credentials.CRED_PERSIST_LOCAL_MACHINE
        ):
            raise VaultError() from None
        return bytes(record["CredentialBlob"]).decode("utf-16-le")

    def set_password(self, service: str, username: str, password: str) -> None:
        credentials = import_module("win32cred")
        credentials.CredWrite(
            {
                "Type": credentials.CRED_TYPE_GENERIC,
                "TargetName": service + ":" + username,
                "UserName": username,
                "CredentialBlob": password,
                "Persist": credentials.CRED_PERSIST_LOCAL_MACHINE,
            },
            0,
        )

    def delete_password(self, service: str, username: str) -> None:
        credentials = import_module("win32cred")
        credentials.CredDelete(service + ":" + username, credentials.CRED_TYPE_GENERIC, 0)


def _native_backend() -> _Backend:
    if any(name.upper().startswith("KEYRING_PROPERTY_") for name in os.environ):
        raise VaultError() from None
    match sys.platform:
        case "win32":
            return _WindowsBackend()
        case "darwin":
            if os.environ.get("KEYCHAIN_PATH"):
                raise VaultError() from None
            module, name = "keyring.backends.macOS", "Keyring"
        case "linux":
            module, name = "keyring.backends.SecretService", "Keyring"
        case _:
            raise VaultError() from None
    return cast(_Backend, getattr(import_module(module), name)())


def _sync_directory(directory: Path) -> None:
    if sys.platform != "win32":
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _create_fence(path: Path) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as marker:
        marker.write(b"pending\n")
        marker.flush()
        os.fsync(marker.fileno())
    _sync_directory(path.parent)


class _Keychain:
    def __init__(self, owner: BinaryIO, mutation_marker: Path) -> None:
        self._owner = owner
        self._marker = mutation_marker
        self._worker: Thread | None = None
        self._closed = False
        self._lifetime = Lock()
        self._mutation_attempted = False

    @property
    def mutation_attempted(self) -> bool:
        return self._mutation_attempted

    def _call(self, operation: Callable[[_Backend], str | None], *, deadline: float) -> str | None:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise VaultError() from None
        result: Future[str | None] = Future()

        def execute() -> None:
            try:
                response = operation(_native_backend())
            except Exception:
                result.set_exception(VaultError())
            else:
                result.set_result(response)
            finally:
                with self._lifetime:
                    self._worker = None
                    if self._closed:
                        self._owner.close()

        worker = Thread(target=execute, daemon=True)
        with self._lifetime:
            if self._closed or self._worker is not None:
                raise VaultError() from None
            worker.start()
            self._worker = worker
        worker.join(remaining)
        if worker.is_alive() or not result.done():
            raise VaultError() from None
        try:
            return result.result()
        except VaultError:
            pass
        raise VaultError() from None

    def get(self, account: str, *, deadline: float) -> str | None:
        return self._call(
            lambda backend: backend.get_password(_SERVICE, account), deadline=deadline
        )

    def _change(self, operation: Callable[[_Backend], None], *, deadline: float) -> None:
        if monotonic() >= deadline:
            raise VaultError() from None
        with self._lifetime:
            if self._closed or self._worker is not None:
                raise VaultError() from None
            self._mutation_attempted = True
        # An interrupted native mutation leaves a fence before it can change authority.
        _create_fence(self._marker)
        self._call(operation, deadline=deadline)
        self._marker.unlink()
        _sync_directory(self._marker.parent)

    def set(self, account: str, value: str, *, deadline: float) -> None:
        def write_and_verify(backend: _Backend) -> None:
            backend.set_password(_SERVICE, account, value)
            if backend.get_password(_SERVICE, account) != value:
                raise VaultError() from None

        self._change(write_and_verify, deadline=deadline)

    def delete(self, account: str, *, deadline: float) -> None:
        if self.get(account, deadline=deadline) is None:
            return

        def delete_and_verify(backend: _Backend) -> None:
            backend.delete_password(_SERVICE, account)
            if backend.get_password(_SERVICE, account) is not None:
                raise VaultError() from None

        self._change(delete_and_verify, deadline=deadline)

    def close(self) -> None:
        with self._lifetime:
            self._closed = True
            # An active native call releases ownership itself once it can no longer mutate.
            if self._worker is None:
                self._owner.close()
