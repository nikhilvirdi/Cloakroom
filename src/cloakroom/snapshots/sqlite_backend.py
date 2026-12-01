"""SQLite snapshots through the online backup API, never a raw copy of a live file."""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Callable
from contextlib import closing, suppress
from hashlib import sha256
from pathlib import Path

from cloakroom.errors import SnapshotError
from cloakroom.snapshots._types import Blob, Staged
from cloakroom.snapshots.store import SnapshotStore, secure_unlink

_HEADER = b"SQLite format 3\x00"
_TEXT_LIMIT = 256 * 1024
_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
_BUSY_TIMEOUT_SECONDS = 5.0


def _require_database(locator: str) -> os.stat_result:
    try:
        info = os.lstat(locator)
        if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & _REPARSE:
            raise SnapshotError() from None
        with open(locator, "rb") as handle:
            if handle.read(len(_HEADER)) != _HEADER:
                raise SnapshotError() from None
    except OSError:
        raise SnapshotError() from None
    return info


def _uri(path: str, *, immutable: bool) -> str:
    suffix = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    return Path(path).absolute().as_uri() + suffix


def _dump(path: str, *, immutable: bool) -> list[str]:
    try:
        with closing(sqlite3.connect(_uri(path, immutable=immutable), uri=True)) as conn:
            conn.execute("PRAGMA query_only = ON")
            return list(conn.iterdump())
    except (sqlite3.Error, UnicodeError):
        raise SnapshotError() from None


def _digest(lines: list[str]) -> str:
    digest = sha256(b"cloakroom.sqlite.logical.v1\x00")
    for line in lines:
        digest.update(line.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


class SqliteBackend:
    """Capture and restore whole databases, comparing logical content rather than raw pages."""

    kind = "sqlite"

    def __init__(self, store: SnapshotStore) -> None:
        self._store = store

    def checksum(self, locator: str) -> str:
        _require_database(locator)
        return _digest(_dump(locator, immutable=False))

    def capture(
        self, ref: str, locator: str, label: str, *, enforce_cap: bool, quiescence: str
    ) -> Blob:
        if quiescence == "unsafe":
            raise SnapshotError() from None
        info = _require_database(locator)
        scratch = self._store.new_stage_path()
        try:
            try:
                with (
                    closing(sqlite3.connect(_uri(locator, immutable=False), uri=True)) as source,
                    closing(sqlite3.connect(scratch)) as copy,
                ):
                    source.execute("PRAGMA query_only = ON")
                    source.backup(copy)
            except sqlite3.Error:
                raise SnapshotError() from None
            size = scratch.stat().st_size
            checksum = _digest(_dump(str(scratch), immutable=True))
            fmode = stat.S_IMODE(info.st_mode)
            if size > self._store.max_bytes:
                if enforce_cap:
                    raise SnapshotError() from None
                return Blob(checksum, "none", size, fmode)
            self._store.write_blob(ref, label, checksum, scratch.read_bytes())
            return Blob(checksum, "aesgcm", size, fmode)
        finally:
            with suppress(SnapshotError):
                secure_unlink(scratch)

    def stage(self, ref: str, label: str, blob: Blob) -> Staged:
        """Unseal the database copy into a private scratch file and verify its content."""
        if blob.mode != "aesgcm":
            raise SnapshotError() from None
        data = self._store.read_blob(ref, label, blob.checksum, sealed=True)
        scratch = self._store.new_stage_path()
        try:
            scratch.write_bytes(data)
            if _digest(_dump(str(scratch), immutable=True)) != blob.checksum:
                raise SnapshotError() from None
        except (OSError, SnapshotError):
            with suppress(SnapshotError):
                secure_unlink(scratch)
            raise SnapshotError() from None
        return Staged(path=scratch)

    def restore(self, locator: str, staged: Staged, blob: Blob) -> None:
        """Replace the live database content through the backup API."""
        if staged.path is None:
            raise SnapshotError() from None
        _require_database(locator)
        try:
            with (
                closing(
                    sqlite3.connect(_uri(str(staged.path), immutable=True), uri=True)
                ) as source,
                closing(sqlite3.connect(locator, timeout=_BUSY_TIMEOUT_SECONDS)) as live,
            ):
                source.backup(live)
        except sqlite3.Error:
            raise SnapshotError() from None

    def cleanup(self, staged: Staged) -> None:
        if staged.path is not None:
            with suppress(SnapshotError):
                secure_unlink(staged.path)

    def staged_text(self, staged: Staged) -> str | None:
        if staged.path is None:
            return None
        return self._bounded(lambda: _dump(str(staged.path), immutable=True))

    def current_text(self, locator: str) -> str | None:
        return self._bounded(lambda: _dump(locator, immutable=False))

    @staticmethod
    def _bounded(read: Callable[[], list[str]]) -> str | None:
        try:
            lines = read()
        except SnapshotError:
            return None
        text = "\n".join(lines)
        return text if len(text) <= _TEXT_LIMIT else None
