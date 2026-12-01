"""Offline operations behind ``cloak key``, ``cloak vault``, ``cloak verify`` and ``cloak undo``.

Vault maintenance changes keys and stored values that a running daemon holds in memory, so it
only runs while cloakd is stopped: the same exclusive lock the daemon takes is taken here, and
a running daemon makes every vault operation refuse.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import timedelta
from pathlib import Path

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.errors import CloakroomError, GatewayError
from cloakroom.gateway.daemon_lock import DaemonLock
from cloakroom.ledger import LedgerStore
from cloakroom.ledger.anchoring import (
    AnchorError,
    FileAnchor,
    anchor_ledger,
    verify_against_anchors,
)
from cloakroom.ports import RollbackReport, WalStatus
from cloakroom.registry import Registry
from cloakroom.snapshots import SnapshotEngine, SnapshotStore
from cloakroom.vault.storage import VaultStorage

OpenVault = Callable[[], AbstractContextManager[VaultStorage]]
_DURATION = re.compile(r"(\d{1,6})([smhd])")
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


class MaintenanceError(CloakroomError):
    """A maintenance command refused or failed. ``reason`` is operator-facing and secret-free."""

    message = "Maintenance failed."

    def __init__(self, reason: str = "") -> None:
        super().__init__()
        self.reason = reason or self.message


def parse_duration(text: str) -> timedelta:
    """``30d``, ``12h``, ``90m`` or ``45s``; anything else is refused."""
    match = _DURATION.fullmatch(text.strip().lower())
    if match is None or int(match.group(1)) == 0:
        raise MaintenanceError("Use a duration such as 30d, 12h, 90m, or 45s.")
    return timedelta(seconds=int(match.group(1)) * _UNITS[match.group(2)])


@contextmanager
def daemon_stopped(paths: RuntimePaths) -> Iterator[None]:
    """Hold the daemon's exclusive lock for the duration, or refuse if cloakd is running."""
    lock = DaemonLock(paths.daemon_lock)
    try:
        lock.acquire()
    except GatewayError:
        raise MaintenanceError("cloakd is running. Stop it before vault maintenance.") from None
    try:
        yield
    finally:
        lock.release()


def rotate_key(
    paths: RuntimePaths,
    *,
    retire_placeholders: bool = False,
    open_vault: OpenVault = VaultStorage.open,
) -> str:
    """Rewrap the data keys under a fresh keychain master key (placeholders keep working).

    With ``retire_placeholders`` the retained values are re-keyed and every existing placeholder
    stops resolving.
    """
    with daemon_stopped(paths), open_vault() as storage:
        if retire_placeholders:
            storage.rotate()
            return "Retained values re-keyed; every earlier placeholder is retired."
        storage.rotate_keys()
        return "Data keys rewrapped under a new keychain master key."


def export_key_backup(
    paths: RuntimePaths,
    output: Path,
    passphrase: str,
    *,
    open_vault: OpenVault = VaultStorage.open,
) -> Path:
    """Write a passphrase-encrypted recovery image to ``output`` (never over an existing file)."""
    if not passphrase:
        raise MaintenanceError("A passphrase is required.")
    with daemon_stopped(paths), open_vault() as storage:
        image = storage.export_backup(passphrase)
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(output, flags, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(image)
    except FileExistsError:
        raise MaintenanceError("The output file already exists; choose a new name.") from None
    except OSError:
        raise MaintenanceError("The backup could not be written there.") from None
    return output


def purge_vault(
    paths: RuntimePaths, older_than: timedelta, *, open_vault: OpenVault = VaultStorage.open
) -> int:
    """Erase mappings older than ``older_than`` and return how many were retired."""
    with daemon_stopped(paths), open_vault() as storage:
        return storage.purge_older_than(older_than)


def verify_ledger(paths: RuntimePaths, anchor_path: Path | None = None) -> tuple[bool, str]:
    """Check the signed hash chain of the execution ledger, and its anchors if given."""
    if not paths.ledger_db.is_file():
        return False, "No ledger exists in this profile."
    ledger = LedgerStore(paths.ledger_db)
    ok, detail = ledger.verify_chain()
    if not ok:
        return False, detail or "Chain broken."
    if anchor_path is None:
        return True, "The ledger chain and every signature verify."
    report = verify_against_anchors(ledger, FileAnchor(anchor_path))
    if not report.ok:
        return False, "Anchor check failed: " + "; ".join(report.problems)
    if report.anchors == 0:
        return True, "The ledger verifies. The anchor file holds no checkpoints yet."
    return True, (
        f"The ledger chain and every signature verify, and the ledger matches all "
        f"{report.anchors} anchored checkpoint(s) (newest at entry {report.latest_seq_no})."
    )


def anchor_ledger_now(paths: RuntimePaths, anchor_path: Path) -> str:
    """Append one signed checkpoint of the ledger's head to ``anchor_path``."""
    if not paths.ledger_db.is_file():
        raise MaintenanceError("No ledger exists in this profile.")
    try:
        anchor = anchor_ledger(LedgerStore(paths.ledger_db), FileAnchor(anchor_path))
    except AnchorError as error:
        raise MaintenanceError(error.reason) from None
    if anchor is None:
        return "Nothing new to anchor: the ledger has not moved since the last checkpoint."
    return f"Anchored the ledger at entry {anchor.seq_no}."


def operator_undo(
    paths: RuntimePaths, tx_id: str, *, snapshot_store: SnapshotStore | None = None
) -> tuple[RollbackReport, int]:
    """Undo a transaction from the command line: verified, newest first, never clobbering.

    Returns the report and the number of ledger entries marked compensated.
    """
    if not paths.ledger_db.is_file():
        raise MaintenanceError("No ledger exists in this profile.")
    ledger = LedgerStore(paths.ledger_db)
    bindings = paths.tool_bindings
    engine = SnapshotEngine(
        Registry(bindings if bindings.is_file() else None, paths.mcp_lock),
        snapshot_store or SnapshotStore(paths.snapshots_dir),
    )
    entries = ledger.committed_r2_entries(tx_id)
    if not entries:
        return RollbackReport("COMPENSATED", ()), 0
    report = engine.verify_and_restore_lifo(entries)
    marked = 0
    if report.status == "COMPENSATED":
        for row_id in report.restored_entry_ids:
            ledger.record_compensation(row_id, WalStatus.COMPENSATED)
            marked += 1
    return report, marked
