"""External checkpoint anchoring: signed digests of the ledger's head, kept somewhere else.

The ledger is a signed hash chain, so it detects edits to old entries. What a chain cannot show
by itself is that the *whole ledger was swapped* for another valid-looking one, or that it was
rolled back to an earlier point, by someone who controls the machine. An anchor is a small
signed record of the ledger's newest entry, appended to a file the ledger's owner does not
rewrite. Checking the ledger against its anchors catches both: the entry at an anchored
position must still have the anchored hash, and the ledger must still reach that far.

The anchor file is itself a chain: each record carries the digest of the one before it and is
signed with the ledger's signing key, so editing, deleting or reordering a record in the middle
is detected.

What this does not give you, stated plainly:

* The file is only as append-only as the place it lives. Pointing it at a location the ledger's
  owner can freely rewrite (the same disk, an unprotected folder) makes it tamper-*evident*
  only for edits in the middle. Removing the newest records from its end cannot be seen from
  the file alone, and verification then simply checks fewer anchors. Use a separate medium, a
  share with append-only permissions, or an off-machine copy for real protection.
* An attacker who also holds the signing key can forge a ledger and fresh anchors. Anchors raise
  the cost of rewriting history; they do not remove trust in the key.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from cloakroom.errors import CloakroomError, LedgerError
from cloakroom.ledger.signing import public_key_id, sign_entry, verify_signature
from cloakroom.ledger.store import LedgerStore

VERSION = 1
GENESIS = "0" * 64


class AnchorError(CloakroomError):
    """An anchor could not be written or read. ``reason`` is operator-facing and secret-free."""

    message = "Checkpoint anchoring failed."

    def __init__(self, reason: str = "") -> None:
        super().__init__()
        self.reason = reason or self.message


@dataclass(frozen=True, slots=True)
class Anchor:
    seq_no: int
    entry_hash: str
    prev: str
    created_at: str
    key_id: str
    digest: str
    signature: str  # hex

    def to_line(self) -> str:
        return json.dumps(
            {
                "v": VERSION,
                "seq_no": self.seq_no,
                "entry_hash": self.entry_hash,
                "prev": self.prev,
                "created_at": self.created_at,
                "key_id": self.key_id,
                "digest": self.digest,
                "signature": self.signature,
            },
            sort_keys=True,
            separators=(",", ":"),
        )


def _digest(seq_no: int, entry_hash: str, prev: str, created_at: str, key_id: str) -> str:
    body = json.dumps(
        {
            "v": VERSION,
            "seq_no": seq_no,
            "entry_hash": entry_hash,
            "prev": prev,
            "created_at": created_at,
            "key_id": key_id,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _parse(line: str) -> Anchor:
    try:
        raw = json.loads(line)
        if not isinstance(raw, dict) or raw.get("v") != VERSION:
            raise AnchorError("An anchor record has an unsupported version.")
        seq_no = raw["seq_no"]
        if type(seq_no) is not int or seq_no < 1:
            raise AnchorError("An anchor record has an invalid sequence number.")
        fields = {
            name: raw[name]
            for name in ("entry_hash", "prev", "created_at", "key_id", "digest", "signature")
        }
        if not all(isinstance(value, str) for value in fields.values()):
            raise AnchorError("An anchor record is malformed.")
        return Anchor(seq_no, **fields)
    except (ValueError, KeyError, TypeError):
        raise AnchorError("An anchor record is not valid JSON.") from None


class FileAnchor:
    """An append-only file of anchor records, one JSON object per line."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> list[Anchor]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        except (OSError, UnicodeError):
            raise AnchorError("The anchor file could not be read.") from None
        return [_parse(line) for line in text.splitlines() if line.strip()]

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        """Hold an OS lock on a sidecar file so two writers (a daemon and ``cloak anchor``) queue."""
        lock_path = self.path.with_name(self.path.name + ".lock")
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0)
        descriptor = os.open(lock_path, flags, 0o600)
        try:
            deadline = time.monotonic() + 30
            if sys.platform == "win32":
                import msvcrt

                while True:
                    try:
                        msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() > deadline:
                            raise AnchorError("The anchor file is busy.") from None
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    os.lseek(descriptor, 0, os.SEEK_SET)
                    msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(descriptor, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)

    def append(self, anchor: Anchor) -> None:
        """Append one record, but only if it extends the chain as it is right now.

        A writer that read the file earlier and was overtaken (by another thread, or by another
        process) is refused instead of forking the chain.
        """
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._exclusive():
                existing = self.read()
                newest = existing[-1].digest if existing else GENESIS
                if anchor.prev != newest:
                    raise AnchorError("The anchor file changed since it was read; not appending.")
                descriptor = os.open(self.path, flags, 0o600)
                with os.fdopen(descriptor, "ab") as handle:
                    handle.write(anchor.to_line().encode("utf-8") + b"\n")
                    handle.flush()
                    os.fsync(handle.fileno())
        except OSError:
            raise AnchorError("The anchor file could not be written.") from None


def _chain_problems(anchors: list[Anchor]) -> list[str]:
    problems: list[str] = []
    previous = GENESIS
    last_seq = 0
    for index, anchor in enumerate(anchors, start=1):
        expected = _digest(
            anchor.seq_no, anchor.entry_hash, anchor.prev, anchor.created_at, anchor.key_id
        )
        if anchor.digest != expected:
            problems.append(f"anchor {index}: its contents do not match its digest")
        if anchor.prev != previous:
            problems.append(
                f"anchor {index}: it does not follow the previous anchor (one was removed or changed)"
            )
        try:
            signature = bytes.fromhex(anchor.signature)
        except ValueError:
            signature = b""
        if not verify_signature(anchor.digest, signature):
            problems.append(
                f"anchor {index}: its signature does not verify with the current ledger key"
            )
        if anchor.seq_no < last_seq:
            problems.append(
                f"anchor {index}: it anchors an earlier position than the one before it"
            )
        previous, last_seq = anchor.digest, max(last_seq, anchor.seq_no)
    return problems


def anchor_ledger(
    ledger: LedgerStore,
    target: FileAnchor,
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Anchor | None:
    """Append a signed checkpoint of the ledger's newest entry, if it has moved.

    Refuses, rather than anchoring, a ledger whose chain does not verify, a ledger that is
    shorter than an earlier anchor, and an anchor file whose own chain is broken. Returns the
    new anchor, or ``None`` when nothing new needs anchoring.
    """
    try:
        valid, _ = ledger.verify_chain()
        tail = ledger.tail() if valid else None
    except LedgerError:
        valid, tail = False, None
    if not valid:
        raise AnchorError("The ledger does not verify; it will not be anchored.")
    if tail is None:
        return None
    anchors = target.read()
    if _chain_problems(anchors):
        raise AnchorError("The anchor file does not verify; it will not be extended.")
    previous = GENESIS
    if anchors:
        latest = anchors[-1]
        previous = latest.digest
        if tail[0] < latest.seq_no or (tail[0] == latest.seq_no and tail[1] != latest.entry_hash):
            raise AnchorError(
                "The ledger is behind or differs from its latest anchor; not anchoring."
            )
        if tail == (latest.seq_no, latest.entry_hash):
            return None
    created_at = clock().astimezone(UTC).isoformat()
    key_id = public_key_id()
    digest = _digest(tail[0], tail[1], previous, created_at, key_id)
    anchor = Anchor(
        tail[0], tail[1], previous, created_at, key_id, digest, sign_entry(digest).hex()
    )
    target.append(anchor)
    return anchor


@dataclass(frozen=True, slots=True)
class AnchorReport:
    ok: bool
    anchors: int
    latest_seq_no: int | None
    problems: tuple[str, ...] = field(default=())


def verify_against_anchors(ledger: LedgerStore, target: FileAnchor) -> AnchorReport:
    """Check the ledger against every anchor: it must reach each one and match its hash."""
    try:
        anchors = target.read()
    except AnchorError as error:
        return AnchorReport(False, 0, None, (error.reason,))
    problems = _chain_problems(anchors)
    try:
        valid, detail = ledger.verify_chain()
        if not valid:
            problems.append(f"the ledger's own chain does not verify ({detail or 'broken'})")
        tail = ledger.tail()
        hashes = {anchor.seq_no: ledger.entry_hash_at(anchor.seq_no) for anchor in anchors}
    except LedgerError:
        # An unreadable ledger (for example one signed by a different key) is a finding, not a crash.
        problems.append("the ledger could not be read or does not verify")
        newest = anchors[-1].seq_no if anchors else None
        return AnchorReport(False, len(anchors), newest, tuple(problems))
    for index, anchor in enumerate(anchors, start=1):
        if tail is None or tail[0] < anchor.seq_no:
            problems.append(
                f"anchor {index}: the ledger is shorter than this anchor (rolled back or replaced)"
            )
            continue
        if hashes[anchor.seq_no] != anchor.entry_hash:
            problems.append(
                f"anchor {index}: the ledger's entry at that position differs (replaced or edited)"
            )
    latest = anchors[-1].seq_no if anchors else None
    return AnchorReport(not problems, len(anchors), latest, tuple(problems))


class PeriodicAnchorer:
    """Anchors the ledger now and then while a daemon runs. Failures are recorded, never fatal."""

    def __init__(self, ledger: LedgerStore, target: FileAnchor, interval_seconds: float) -> None:
        if interval_seconds <= 0:
            raise AnchorError("The anchor interval must be positive.")
        self._ledger, self._target, self._interval = ledger, target, interval_seconds
        self._task: asyncio.Task[None] | None = None
        self._busy = threading.Lock()  # a cancelled task can leave a checkpoint running in a thread
        self.last_error: str | None = None
        self.anchored = 0

    def anchor_once(self) -> Anchor | None:
        with self._busy:
            return self._anchor_once()

    def _anchor_once(self) -> Anchor | None:
        try:
            anchor = anchor_ledger(self._ledger, self._target)
        except AnchorError as error:
            self.last_error = error.reason
            return None
        except Exception:  # an anchoring fault must never take the daemon down
            self.last_error = "Checkpoint anchoring failed."
            return None
        self.last_error = None
        self.anchored += anchor is not None
        return anchor

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            await asyncio.to_thread(self.anchor_once)

    def start(self) -> None:
        self.anchor_once()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        await asyncio.to_thread(self.anchor_once)  # a last checkpoint on the way out
