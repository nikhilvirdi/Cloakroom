"""Private per-user vault location and process ownership."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import BinaryIO

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.configuration.private_paths import (
    _check_private as _check_private,
)
from cloakroom.configuration.private_paths import (
    _create_private_directory as _create_private_directory,
)
from cloakroom.configuration.private_paths import (
    _windows_sid as _windows_sid,
)

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl


def _profile_directory() -> Path:
    return RuntimePaths().root


def _take_owner(directory: Path) -> BinaryIO:
    _create_private_directory(directory)
    _check_private(directory, directory=True)
    path = directory / "owner.lock"
    with_fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    lock = os.fdopen(with_fd, "r+b")
    try:
        _check_private(path)
        if sys.platform == "win32":
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BaseException:
        lock.close()
        raise
    return lock
