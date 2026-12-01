"""Exclusive single-instance lock and private runtime directories for cloakd."""

from __future__ import annotations

import os
import sys
from contextlib import suppress
from importlib import import_module
from pathlib import Path
from types import TracebackType

from cloakroom.configuration.private_paths import _check_private, _create_private_directory
from cloakroom.errors import GatewayError


def ensure_private_directory(path: Path) -> None:
    """Create ``path`` and any missing parents as owner-only directories."""
    try:
        missing: list[Path] = []
        current = path.absolute()
        while not current.exists():
            missing.append(current)
            current = current.parent
        for directory in reversed(missing):
            _create_private_directory(directory)
        _check_private(path.absolute(), directory=True)
    except Exception:
        raise GatewayError() from None


class DaemonLock:
    """Advisory OS lock held for the daemon's lifetime and dropped by the OS on any exit."""

    def __init__(self, path: Path) -> None:
        self.path = path.absolute()
        self.pid_path = self.path.with_suffix(".pid")
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self) -> None:
        """Take the lock without waiting; a second daemon fails closed."""
        if self._fd is not None:
            raise GatewayError() from None
        ensure_private_directory(self.path.parent)
        try:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        except OSError:
            raise GatewayError() from None
        try:
            if sys.platform == "win32":
                if os.fstat(fd).st_size == 0:
                    os.write(fd, b"\0")
                os.lseek(fd, 0, os.SEEK_SET)
                import_module("msvcrt").locking(fd, 2, 1)  # LK_NBLCK
            else:
                import_module("fcntl").flock(fd, 2 | 4)  # LOCK_EX | LOCK_NB
        except (OSError, ImportError):
            os.close(fd)
            raise GatewayError() from None
        self._fd = fd
        with suppress(OSError):
            self.pid_path.write_text(str(os.getpid()), encoding="ascii")

    def release(self) -> None:
        fd, self._fd = self._fd, None
        if fd is None:
            return
        with suppress(OSError):
            self.pid_path.unlink()
        try:
            if sys.platform == "win32":
                os.lseek(fd, 0, os.SEEK_SET)
                with suppress(OSError):
                    import_module("msvcrt").locking(fd, 0, 1)  # LK_UNLCK
            else:
                with suppress(OSError):
                    import_module("fcntl").flock(fd, 8)  # LOCK_UN
        finally:
            os.close(fd)

    def __enter__(self) -> DaemonLock:
        self.acquire()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()
