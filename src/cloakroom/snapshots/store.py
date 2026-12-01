"""Private, encrypted storage for pre-state snapshots."""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import stat
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import suppress
from hashlib import sha256
from importlib import import_module
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.configuration.private_paths import _check_private, _create_private_directory
from cloakroom.errors import SnapshotError
from cloakroom.snapshots.keys import KEY_BYTES, load_or_create_key

DEFAULT_MAX_BYTES = 50 * 1024 * 1024
DEFAULT_TTL_SECONDS = 7 * 24 * 60 * 60

_REF = re.compile(r"[0-9a-f]{64}")
_MAGIC = b"CSN1"
_NONCE_BYTES = 12
_BINARY = getattr(os, "O_BINARY", 0)
_TEMP_PREFIXES = (".tmp-", ".stage-")
_FICLONE = 0x40049409


def _reflink(source: str, destination: str) -> bool:
    """Create a copy-on-write clone, reporting False where the platform has none."""
    try:
        if sys.platform.startswith("linux"):
            fcntl = import_module("fcntl")
            with open(source, "rb") as src, open(destination, "xb") as dst:
                fcntl.ioctl(dst.fileno(), _FICLONE, src.fileno())
            return True
        if sys.platform == "darwin":
            ctypes = import_module("ctypes")
            libc = ctypes.CDLL(None, use_errno=True)
            return bool(libc.clonefile(os.fsencode(source), os.fsencode(destination), 0) == 0)
    except Exception:
        with suppress(OSError):
            os.unlink(destination)
    return False


def secure_unlink(path: Path) -> None:
    """Overwrite then remove a file. Best effort: copy-on-write media may retain old blocks."""
    try:
        size = path.lstat().st_size
        if stat.S_ISREG(path.lstat().st_mode):
            with suppress(OSError), open(path, "r+b") as handle:
                remaining = size
                while remaining > 0:
                    chunk = min(remaining, 1 << 20)
                    handle.write(b"\x00" * chunk)
                    remaining -= chunk
                handle.flush()
                os.fsync(handle.fileno())
        path.unlink()
    except FileNotFoundError:
        return
    except OSError:
        raise SnapshotError() from None


class SnapshotStore:
    """Owner-only directory of AES-256-GCM sealed manifests and pre/post state blobs."""

    def __init__(
        self,
        root: Path | None = None,
        *,
        key: bytes | None = None,
        max_bytes: int = DEFAULT_MAX_BYTES,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        clock: Callable[[], float] = time.time,
        reflink: Callable[[str, str], bool] = _reflink,
    ) -> None:
        if (
            type(max_bytes) is not int
            or max_bytes <= 0
            or type(ttl_seconds) not in (int, float)
            or ttl_seconds <= 0
            or (key is not None and (type(key) is not bytes or len(key) != KEY_BYTES))
        ):
            raise SnapshotError() from None
        self.max_bytes = max_bytes
        self.ttl_seconds = float(ttl_seconds)
        self._clock = clock
        self._reflink = reflink
        try:
            self.root = (RuntimePaths().snapshots_dir if root is None else root).absolute()
            parent = self.root.parent
            if not parent.exists():
                parent.parent.mkdir(parents=True, exist_ok=True)
                _create_private_directory(parent)
            _create_private_directory(self.root)
            _check_private(self.root, directory=True)
        except Exception:
            raise SnapshotError() from None
        material = key if key is not None else load_or_create_key()
        self._aead = AESGCM(material)
        # References use a purpose-separated key so they never reveal the sealing key.
        self._ref_key = hmac.new(material, b"cloakroom.snapshot.ref-key", sha256).digest()

    def now(self) -> float:
        return self._clock()

    # -- naming ---------------------------------------------------------------------------------

    def ref_for(self, entry_id: str) -> str:
        """Derive the opaque, unguessable reference for one ledger entry."""
        return hmac.new(self._ref_key, b"ref\x00" + entry_id.encode("utf-8"), sha256).hexdigest()

    def _path(self, ref: str, suffix: str) -> Path:
        if type(ref) is not str or _REF.fullmatch(ref) is None:
            raise SnapshotError() from None
        return self.root / f"{ref}.{suffix}"

    # -- sealed records ---------------------------------------------------------------------------

    def _seal(self, plaintext: bytes, aad: str) -> bytes:
        nonce = secrets.token_bytes(_NONCE_BYTES)
        return _MAGIC + nonce + self._aead.encrypt(nonce, plaintext, aad.encode("utf-8"))

    def _open(self, sealed: bytes, aad: str) -> bytes:
        head = len(_MAGIC) + _NONCE_BYTES
        if len(sealed) < head + 16 or not sealed.startswith(_MAGIC):
            raise SnapshotError() from None
        try:
            return self._aead.decrypt(
                sealed[len(_MAGIC) : head], sealed[head:], aad.encode("utf-8")
            )
        except Exception:
            raise SnapshotError() from None

    def _write(self, path: Path, data: bytes) -> None:
        temp = self.root / f".tmp-{secrets.token_hex(8)}"
        try:
            fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY, 0o600)
            try:
                view = memoryview(data)
                while view:
                    view = view[os.write(fd, view) :]
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(temp, path)
        except OSError:
            with suppress(OSError):
                os.unlink(temp)
            raise SnapshotError() from None

    def _read(self, path: Path) -> bytes | None:
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > self.max_bytes * 2 + 4096:
                raise SnapshotError() from None
            return path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError:
            raise SnapshotError() from None

    def write_meta(self, ref: str, meta: dict[str, Any]) -> None:
        body = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self._write(self._path(ref, "meta"), self._seal(body, f"meta|{ref}"))

    def read_meta(self, ref: str) -> dict[str, Any] | None:
        sealed = self._read(self._path(ref, "meta"))
        if sealed is None:
            return None
        try:
            meta = json.loads(self._open(sealed, f"meta|{ref}"))
        except ValueError:
            raise SnapshotError() from None
        if type(meta) is not dict:
            raise SnapshotError() from None
        return meta

    # -- state blobs ------------------------------------------------------------------------------

    def write_blob(self, ref: str, label: str, checksum: str, data: bytes) -> None:
        self._write(self._path(ref, label), self._seal(data, f"blob|{ref}|{label}|{checksum}"))

    def clone_blob(self, ref: str, label: str, source: str) -> bool:
        """Clone a file into the store without reading it. False means fall back to sealing."""
        destination = self._path(ref, label)
        temp = self.root / f".tmp-{secrets.token_hex(8)}"
        if not self._reflink(source, str(temp)):
            return False
        try:
            os.chmod(temp, 0o600)
            os.replace(temp, destination)
        except OSError:
            with suppress(OSError):
                os.unlink(temp)
            raise SnapshotError() from None
        return True

    def read_blob(self, ref: str, label: str, checksum: str, *, sealed: bool) -> bytes:
        raw = self._read(self._path(ref, label))
        if raw is None:
            raise SnapshotError() from None
        return self._open(raw, f"blob|{ref}|{label}|{checksum}") if sealed else raw

    def blob_path(self, ref: str, label: str) -> Path:
        return self._path(ref, label)

    def new_stage_path(self) -> Path:
        """Reserve an owner-only scratch file inside the store."""
        try:
            fd, name = tempfile.mkstemp(prefix=".stage-", dir=self.root)
            os.close(fd)
        except OSError:
            raise SnapshotError() from None
        return Path(name)

    # -- lifecycle --------------------------------------------------------------------------------

    def remove(self, ref: str) -> None:
        for suffix in ("meta", "pre", "post"):
            secure_unlink(self._path(ref, suffix))

    def expire(self) -> int:
        """Remove snapshots older than the TTL, plus crashed-write leftovers; count snapshots."""
        cutoff = self._clock() - self.ttl_seconds
        removed = 0
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            raise SnapshotError() from None
        for name in names:
            path = self.root / name
            ref, _, suffix = name.partition(".")
            try:
                mtime = path.lstat().st_mtime
            except OSError:
                continue
            if suffix == "meta" and _REF.fullmatch(ref):
                stamp = mtime
                with suppress(SnapshotError):
                    meta = self.read_meta(ref)
                    created = None if meta is None else meta.get("created_at")
                    if isinstance(created, int | float):
                        stamp = float(created)
                stale = stamp < cutoff
                if stale:
                    self.remove(ref)
                    removed += 1
            elif (
                (suffix in ("pre", "post") and _REF.fullmatch(ref))
                or name.startswith(_TEMP_PREFIXES)
            ) and mtime < cutoff:
                with suppress(SnapshotError):
                    secure_unlink(path)
        return removed
