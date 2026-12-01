"""Filesystem snapshots: reflink where available, AES-256-GCM sealed copy otherwise."""

from __future__ import annotations

import os
import secrets
import stat
from contextlib import suppress
from hashlib import sha256
from pathlib import Path

from cloakroom.errors import SnapshotError
from cloakroom.snapshots._types import Blob, Staged
from cloakroom.snapshots.store import SnapshotStore, secure_unlink

# A target that does not exist yet is a state of its own: undo deletes what the tool created.
ABSENT_CHECKSUM = sha256(b"cloakroom.snapshot.absent.v1").hexdigest()

_BINARY = getattr(os, "O_BINARY", 0)
_CHUNK = 1 << 20
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
_TEXT_LIMIT = 256 * 1024


def _stat_target(locator: str) -> os.stat_result | None:
    """Return the target's status, None when absent; links and non-files are refused."""
    try:
        info = os.lstat(locator)
    except FileNotFoundError:
        return None
    except OSError:
        raise SnapshotError() from None
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
        raise SnapshotError() from None
    return info


def _hash_file(path: str) -> str:
    digest = sha256()
    try:
        with open(path, "rb") as handle:
            while chunk := handle.read(_CHUNK):
                digest.update(chunk)
    except OSError:
        raise SnapshotError() from None
    return digest.hexdigest()


def decode_text(data: bytes | None) -> str | None:
    """Render content for a diff only when it is small, valid UTF-8 text."""
    if data is None or len(data) > _TEXT_LIMIT or b"\x00" in data:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeError:
        return None


class FsBackend:
    """Capture, verify, and restore single regular files."""

    kind = "fs"

    def __init__(self, store: SnapshotStore) -> None:
        self._store = store

    def checksum(self, locator: str) -> str:
        """SHA-256 of the file's bytes, or the absent sentinel when it does not exist."""
        return ABSENT_CHECKSUM if _stat_target(locator) is None else _hash_file(locator)

    def capture(
        self, ref: str, locator: str, label: str, *, enforce_cap: bool, quiescence: str
    ) -> Blob:
        info = _stat_target(locator)
        if info is None:
            return Blob(ABSENT_CHECKSUM, "absent", 0)
        fmode = stat.S_IMODE(info.st_mode)
        limit = self._store.max_bytes
        if info.st_size > limit:
            if enforce_cap:
                raise SnapshotError() from None
            return Blob(_hash_file(locator), "none", info.st_size, fmode)
        if self._store.clone_blob(ref, label, locator):
            path = self._store.blob_path(ref, label)
            checksum, size = _hash_file(str(path)), path.stat().st_size
            if size > limit:
                secure_unlink(path)
                if enforce_cap:
                    raise SnapshotError() from None
                return Blob(checksum, "none", size, fmode)
            return Blob(checksum, "reflink", size, fmode)
        try:
            fd = os.open(locator, os.O_RDONLY | _BINARY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as handle:
                data = handle.read(limit + 1)
        except OSError:
            raise SnapshotError() from None
        checksum = sha256(data).hexdigest()
        if len(data) > limit:
            if enforce_cap:
                raise SnapshotError() from None
            return Blob(_hash_file(locator), "none", len(data), fmode)
        self._store.write_blob(ref, label, checksum, data)
        return Blob(checksum, "aesgcm", len(data), fmode)

    def stage(self, ref: str, label: str, blob: Blob) -> Staged:
        """Load content and prove it still matches its recorded checksum."""
        if blob.mode == "absent":
            if blob.checksum != ABSENT_CHECKSUM:
                raise SnapshotError() from None
            return Staged()
        if not blob.stored:
            raise SnapshotError() from None
        data = self._store.read_blob(ref, label, blob.checksum, sealed=blob.mode == "aesgcm")
        if sha256(data).hexdigest() != blob.checksum:
            raise SnapshotError() from None
        return Staged(data=data)

    def restore(self, locator: str, staged: Staged, blob: Blob) -> None:
        """Atomically put the staged content back, or remove a file the tool created."""
        info = _stat_target(locator)
        if staged.data is None:
            if info is not None:
                try:
                    os.unlink(locator)
                except OSError:
                    raise SnapshotError() from None
            return
        temp = Path(locator).with_name(f".cloak-restore-{secrets.token_hex(8)}")
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY, 0o600)
            try:
                view = memoryview(staged.data)
                while view:
                    view = view[os.write(fd, view) :]
                os.fsync(fd)
            finally:
                os.close(fd)
            if blob.fmode is not None:
                with suppress(OSError):
                    os.chmod(temp, blob.fmode)
            os.replace(temp, locator)
        except OSError:
            with suppress(OSError):
                os.unlink(temp)
            raise SnapshotError() from None

    def cleanup(self, staged: Staged) -> None:
        """Staged filesystem content lives in memory only."""

    def staged_text(self, staged: Staged) -> str | None:
        return "" if staged.data is None else decode_text(staged.data)

    def current_text(self, locator: str) -> str | None:
        try:
            info = _stat_target(locator)
            if info is None:
                return ""
            if info.st_size > _TEXT_LIMIT:
                return None
            with open(locator, "rb") as handle:
                return decode_text(handle.read(_TEXT_LIMIT + 1))
        except (OSError, SnapshotError):
            return None
