"""Unit tests for B-03 pre-state snapshots, verified LIFO undo, and conflict reporting."""

from __future__ import annotations

import os
import sqlite3
import stat
import sys
from contextlib import closing
from dataclasses import dataclass, field, replace
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.configuration.private_paths import _check_private
from cloakroom.errors import SnapshotError
from cloakroom.ports import (
    CanonicalPayload,
    PolicyAction,
    PreparedCall,
    ReversibilityClass,
    SinkClass,
    SnapshotAuthorization,
    SnapshotReceipt,
    SnapshotTarget,
    ToolBinding,
    ToolRequest,
    WalEntry,
    WalStatus,
)
from cloakroom.snapshots import SnapshotEngine, SnapshotStore, keys
from cloakroom.snapshots import store as store_module
from cloakroom.snapshots._types import Staged
from cloakroom.snapshots.fs_backend import ABSENT_CHECKSUM

KEY = bytes(range(32))
NO_REFLINK = lambda source, destination: False  # noqa: E731


class _Registry:
    """Binding lookup keyed by server so one engine can serve every target kind."""

    def get_binding(self, server_id: str, tool_name: str) -> ToolBinding:
        table: dict[str, dict[str, Any]] = {
            "documents": {"snapshot_kind": "fs", "quiescence_model": "between_calls"},
            "database": {"snapshot_kind": "sqlite", "quiescence_model": "coordinated"},
            "unsafe_db": {"snapshot_kind": "sqlite", "quiescence_model": "unsafe"},
            "mail": {"snapshot_kind": "none", "r_class": ReversibilityClass.R4},
        }
        extra = dict(table[server_id])
        extra.setdefault("r_class", ReversibilityClass.R2)
        return ToolBinding(server_id, tool_name, sink_class=SinkClass.LOCAL_CLOSED, **extra)

    def verify_pin(self, *args: Any) -> Any:  # pragma: no cover - port filler
        raise NotImplementedError

    def accept_pin(self, *args: Any) -> Any:  # pragma: no cover - port filler
        raise NotImplementedError


@dataclass
class Clock:
    now: float = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@dataclass
class Harness:
    root: Path
    clock: Clock
    store: SnapshotStore
    engine: SnapshotEngine
    seq: int = 0
    counter: int = 0
    log: list[WalEntry] = field(default_factory=list)

    def target(
        self,
        locator: Path,
        *,
        server: str = "documents",
        kind: str = "fs",
        r_class: ReversibilityClass = ReversibilityClass.R2,
        entry_id: str | None = None,
    ) -> SnapshotTarget:
        self.counter += 1
        entry_id = entry_id or f"entry-{self.counter}"
        request = ToolRequest(
            "session",
            self.counter,
            "tx-1",
            server,
            "write",
            "a" * 64,
            "b" * 64,
            ReversibilityClass.R2,
            SinkClass.LOCAL_CLOSED,
            CanonicalPayload(f'{{"n":{self.counter}}}'.encode()),
        )
        call = PreparedCall(
            entry_id, request, ("vault", 1), request.cloaked_args.sha256, PolicyAction.ALLOW
        )
        return SnapshotTarget(SnapshotAuthorization(call), kind, str(locator))  # type: ignore[arg-type]

    def entry(
        self,
        target: SnapshotTarget,
        receipt: SnapshotReceipt,
        post: str | None,
        status: WalStatus = WalStatus.COMMITTED,
    ) -> WalEntry:
        self.seq += 1
        call = target.call
        return WalEntry(
            self.seq,
            call.entry_id,
            "session",
            "tx-1",
            call.request.request_id,
            "00-trace",
            None,
            "documents.write",
            "a" * 64,
            "b" * 64,
            ReversibilityClass.R2,
            SinkClass.LOCAL_CLOSED,
            (),
            (),
            "{}",
            None,
            call.hydrated_payload_hash,
            receipt.pre_snapshot_ref,
            receipt.pre_checksum,
            post,
            status,
            "0" * 64,
            "1" * 64,
            b"sig",
        )

    def write_file(self, path: Path, content: bytes) -> WalEntry:
        """Run one simulated R2 file write through capture, execution, and post checksum."""
        target = self.target(path)
        receipt = self.engine.capture_pre_state(target)
        path.write_bytes(content)
        entry = self.entry(target, receipt, self.engine.compute_post_checksum(target))
        self.log.append(entry)
        return entry

    def write_db(self, path: Path, statement: str) -> WalEntry:
        target = self.target(path, server="database", kind="sqlite")
        receipt = self.engine.capture_pre_state(target)
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute(statement)
        entry = self.entry(target, receipt, self.engine.compute_post_checksum(target))
        self.log.append(entry)
        return entry


def _make(root: Path, **options: Any) -> Harness:
    clock = Clock()
    options.setdefault("reflink", NO_REFLINK)
    store = SnapshotStore(root / "snapshots", key=KEY, clock=clock, **options)
    return Harness(root, clock, store, SnapshotEngine(_Registry(), store))


@pytest.fixture
def h(tmp_path: Path) -> Harness:
    (tmp_path / "work").mkdir()
    return _make(tmp_path)


@pytest.fixture
def work(tmp_path: Path) -> Path:
    return tmp_path / "work"


def _db(path: Path, *, wal: bool = False) -> Path:
    with closing(sqlite3.connect(path)) as conn, conn:
        if wal:
            conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        conn.execute("INSERT INTO notes (body) VALUES ('original')")
    return path


def _rows(path: Path) -> list[tuple[int, str]]:
    with closing(sqlite3.connect(path)) as conn:
        return list(conn.execute("SELECT id, body FROM notes ORDER BY id"))


# -- filesystem capture and undo ---------------------------------------------------------------


def test_file_write_is_undone_with_verified_checksums(h: Harness, work: Path) -> None:
    path = work / "bill.txt"
    path.write_bytes(b"original balance 100\n")
    entry = h.write_file(path, b"changed balance 999\n")
    assert entry.pre_checksum == sha256(b"original balance 100\n").hexdigest()
    assert entry.post_checksum == sha256(b"changed balance 999\n").hexdigest()

    report = h.engine.verify_and_restore_lifo(h.log)

    assert report.status == "COMPENSATED"
    assert report.restored_entry_ids == (entry.entry_id,)
    assert report.conflict_diff is None
    assert path.read_bytes() == b"original balance 100\n"
    assert not [p for p in work.iterdir() if p.name != "bill.txt"], "no restore temp files remain"


def test_receipt_is_bound_to_the_call_and_opaque(h: Harness, work: Path) -> None:
    path = work / "a.txt"
    path.write_bytes(b"one")
    target = h.target(path)
    receipt = h.engine.capture_pre_state(target)

    assert receipt.snapshot_kind == "fs"
    assert receipt.entry_id == target.call.entry_id
    assert receipt.hydrated_payload_hash == target.call.hydrated_payload_hash
    assert receipt.pre_checksum == sha256(b"one").hexdigest()
    assert str(path) not in receipt.pre_snapshot_ref and "a.txt" not in receipt.pre_snapshot_ref
    assert h.engine.verify_receipt(target.call, receipt)
    assert not h.engine.verify_receipt(target.call, replace(receipt, pre_snapshot_ref="f" * 64))
    assert not h.engine.verify_receipt(target.call, replace(receipt, pre_checksum="0" * 64))
    assert not h.engine.verify_receipt(target.call, replace(receipt, entry_id="other"))
    assert not h.engine.verify_receipt(
        target.call, replace(receipt, hydrated_payload_hash="0" * 64)
    )
    other = h.target(path)
    assert not h.engine.verify_receipt(other.call, receipt)
    assert not h.engine.verify_receipt(target.call, "not a receipt")  # type: ignore[arg-type]


def test_snapshots_are_sealed_at_rest_and_store_is_private(h: Harness, work: Path) -> None:
    secret = b"patient SSN 123-45-6789 and balance"
    path = work / "secret.txt"
    path.write_bytes(secret)
    target = h.target(path)
    h.engine.capture_pre_state(target)
    h.engine.compute_post_checksum(target)

    stored = [p for p in h.store.root.iterdir() if p.is_file()]
    assert {p.suffix for p in stored} == {".meta", ".pre", ".post"}
    for file in stored:
        blob = file.read_bytes()
        assert secret not in blob and b"secret.txt" not in blob and str(work).encode() not in blob
        if sys.platform != "win32":
            assert stat.S_IMODE(file.stat().st_mode) == 0o600
    _check_private(h.store.root, directory=True)


def test_blob_or_manifest_tampering_fails_closed_without_touching_target(
    h: Harness, work: Path
) -> None:
    path = work / "t.txt"
    path.write_bytes(b"before")
    entry = h.write_file(path, b"after")
    blob = h.store.root / f"{entry.pre_snapshot_ref}.pre"
    sealed = bytearray(blob.read_bytes())
    sealed[-1] ^= 0xFF
    blob.write_bytes(bytes(sealed))

    report = h.engine.verify_and_restore_lifo(h.log)

    assert report.status == "COMPENSATION_FAILED"
    assert report.restored_entry_ids == ()
    assert path.read_bytes() == b"after"

    meta = h.store.root / f"{entry.pre_snapshot_ref}.meta"
    meta.write_bytes(b"CSN1" + b"\x00" * 40)
    assert h.engine.verify_and_restore_lifo(h.log).status == "COMPENSATION_FAILED"
    assert path.read_bytes() == b"after"


def test_external_edit_yields_three_way_conflict_and_zero_clobbering(
    h: Harness, work: Path
) -> None:
    path = work / "letter.txt"
    path.write_bytes(b"line1\nline2\n")
    entry = h.write_file(path, b"line1\nline2 by tool\n")
    path.write_bytes(b"line1\nline2 by tool\nline3 typed by the user\n")
    snapshot_files = sorted(p.name for p in h.store.root.iterdir())

    report = h.engine.verify_and_restore_lifo(h.log)

    assert report.status == "CONFLICT_STALE_STATE"
    assert report.restored_entry_ids == ()
    assert report.synthetic_notice is None
    assert path.read_bytes() == b"line1\nline2 by tool\nline3 typed by the user\n"
    assert sorted(p.name for p in h.store.root.iterdir()) == snapshot_files
    diff = report.conflict_diff or ""
    assert entry.entry_id in diff and "documents.write" in diff
    assert f"sha256:{entry.pre_checksum}" in diff and f"sha256:{entry.post_checksum}" in diff
    assert "-line2" in diff and "+line2 by tool" in diff, "pre -> post section"
    assert "+line3 typed by the user" in diff, "post -> current section"
    assert str(work) not in diff and "letter.txt" not in diff, "no raw OS path in the report"


def test_conflict_with_binary_content_reports_checksums_only(h: Harness, work: Path) -> None:
    path = work / "blob.bin"
    path.write_bytes(b"\x00\x01\x02")
    h.write_file(path, b"\x00\x09\x09")
    path.write_bytes(b"\x00\xff")

    report = h.engine.verify_and_restore_lifo(h.log)

    assert report.status == "CONFLICT_STALE_STATE"
    assert "content not shown" in (report.conflict_diff or "")
    assert path.read_bytes() == b"\x00\xff"


def test_lifo_restores_newest_first_across_files_and_chained_writes(h: Harness, work: Path) -> None:
    a, b = work / "a.txt", work / "b.txt"
    a.write_bytes(b"a0")
    b.write_bytes(b"b0")
    first = h.write_file(a, b"a1")
    second = h.write_file(b, b"b1")
    third = h.write_file(a, b"a2")  # chained: pre(third) == post(first)
    assert third.pre_checksum == first.post_checksum

    shuffled = [second, third, first]  # input order must not matter
    report = h.engine.verify_and_restore_lifo(shuffled)

    assert report.status == "COMPENSATED"
    assert report.restored_entry_ids == (third.entry_id, second.entry_id, first.entry_id)
    assert a.read_bytes() == b"a0" and b.read_bytes() == b"b0"
    notice = report.synthetic_notice or ""
    assert notice.startswith("[CLOAKROOM ROLLBACK NOTICE] 3 earlier action(s)")
    assert (
        notice.index(third.entry_id) < notice.index(second.entry_id) < notice.index(first.entry_id)
    )
    assert str(work) not in notice
    assert not [p for p in h.store.root.iterdir() if p.is_file()], "consumed snapshots are removed"


def test_one_conflicting_target_prevents_every_restore(h: Harness, work: Path) -> None:
    a, b = work / "a.txt", work / "b.txt"
    a.write_bytes(b"a0")
    b.write_bytes(b"b0")
    h.write_file(a, b"a1")
    h.write_file(b, b"b1")
    a.write_bytes(b"a-edited-by-user")  # the older write's target conflicts

    report = h.engine.verify_and_restore_lifo(h.log)

    assert report.status == "CONFLICT_STALE_STATE"
    assert a.read_bytes() == b"a-edited-by-user"
    assert b.read_bytes() == b"b1", "the newer, non-conflicting write stays untouched too"


def test_undo_is_idempotent_for_already_compensated_entries(h: Harness, work: Path) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    entry = h.write_file(path, b"y")
    assert h.engine.verify_and_restore_lifo(h.log).status == "COMPENSATED"
    again = h.engine.verify_and_restore_lifo([replace(entry, status=WalStatus.COMPENSATED)])
    assert again.status == "COMPENSATED" and again.restored_entry_ids == ()
    assert path.read_bytes() == b"x"


def test_created_file_is_removed_on_undo_and_protected_when_edited(h: Harness, work: Path) -> None:
    path = work / "new.txt"
    entry = h.write_file(path, b"created by tool")
    assert entry.pre_checksum == ABSENT_CHECKSUM
    assert h.engine.verify_and_restore_lifo(h.log).status == "COMPENSATED"
    assert not path.exists()

    entry = h.write_file(path, b"created again")
    path.write_bytes(b"created again, then edited")
    assert h.engine.verify_and_restore_lifo([entry]).status == "CONFLICT_STALE_STATE"
    assert path.read_bytes() == b"created again, then edited"


def test_deleted_file_conflicts_instead_of_being_recreated_silently(h: Harness, work: Path) -> None:
    path = work / "gone.txt"
    path.write_bytes(b"x")
    h.write_file(path, b"y")
    path.unlink()
    report = h.engine.verify_and_restore_lifo(h.log)
    assert report.status == "CONFLICT_STALE_STATE" and not path.exists()


def test_only_committed_snapshot_entries_are_undone(h: Harness, work: Path) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    committed = h.write_file(path, b"y")
    plain = replace(committed, entry_id="plain", pre_snapshot_ref=None, seq_no=99)
    plain = replace(plain, reversibility_class=ReversibilityClass.R0)
    failed = replace(committed, entry_id="failed", status=WalStatus.FAILED, seq_no=98)
    denied = replace(committed, entry_id="denied", status=WalStatus.DENIED, seq_no=97)

    report = h.engine.verify_and_restore_lifo([plain, failed, denied, committed])

    assert report.restored_entry_ids == (committed.entry_id,)
    assert path.read_bytes() == b"x"
    nothing = h.engine.verify_and_restore_lifo([plain, failed])
    assert nothing.status == "COMPENSATED" and nothing.restored_entry_ids == ()


@pytest.mark.parametrize("status", [WalStatus.UNCERTAIN])
def test_uncertain_or_unsnapshotted_r2_entries_fail_closed(
    h: Harness, work: Path, status: WalStatus
) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    entry = h.write_file(path, b"y")
    assert h.engine.verify_and_restore_lifo([replace(entry, status=status)]).status == (
        "COMPENSATION_FAILED"
    )
    missing_ref = replace(entry, pre_snapshot_ref=None)
    assert h.engine.verify_and_restore_lifo([missing_ref]).status == "COMPENSATION_FAILED"
    missing_post = replace(entry, post_checksum=None)
    assert h.engine.verify_and_restore_lifo([missing_post]).status == "COMPENSATION_FAILED"
    assert path.read_bytes() == b"y"


def test_forged_or_foreign_snapshot_references_are_rejected(h: Harness, work: Path) -> None:
    a, b = work / "a.txt", work / "b.txt"
    a.write_bytes(b"a0")
    b.write_bytes(b"b0")
    first = h.write_file(a, b"a1")
    second = h.write_file(b, b"b1")
    for forged in (
        replace(first, pre_snapshot_ref="../../etc/passwd"),
        replace(first, pre_snapshot_ref=second.pre_snapshot_ref),  # another entry's snapshot
        replace(first, pre_snapshot_ref="f" * 64),  # well-formed but never issued
        replace(first, pre_checksum="0" * 64),  # ledger/manifest disagreement
    ):
        assert h.engine.verify_and_restore_lifo([forged]).status == "COMPENSATION_FAILED"
    assert (a.read_bytes(), b.read_bytes()) == (b"a1", b"b1")
    assert h.engine.verify_and_restore_lifo("nope").status == "COMPENSATION_FAILED"  # type: ignore[arg-type]
    assert h.engine.verify_and_restore_lifo(["nope"]).status == "COMPENSATION_FAILED"  # type: ignore[list-item]


def test_failed_restore_midway_reports_progress_and_stops(
    h: Harness, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = work / "a.txt", work / "b.txt"
    a.write_bytes(b"a0")
    b.write_bytes(b"b0")
    first = h.write_file(a, b"a1")
    second = h.write_file(b, b"b1")
    backend = h.engine._backends["fs"]
    real = backend.restore
    calls: list[str] = []

    def flaky(locator: str, staged: Any, blob: Any) -> None:
        calls.append(locator)
        if len(calls) == 2:
            raise SnapshotError()
        real(locator, staged, blob)

    monkeypatch.setattr(backend, "restore", flaky)
    report = h.engine.verify_and_restore_lifo(h.log)

    assert report.status == "COMPENSATION_FAILED"
    assert report.restored_entry_ids == (second.entry_id,)
    assert (a.read_bytes(), b.read_bytes()) == (b"a1", b"b0")
    assert first.entry_id not in report.restored_entry_ids


def test_restored_state_that_does_not_match_pre_checksum_is_reported_failed(
    h: Harness, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    h.write_file(path, b"y")
    backend = h.engine._backends["fs"]
    monkeypatch.setattr(backend, "restore", lambda locator, staged, blob: None)
    report = h.engine.verify_and_restore_lifo(h.log)
    assert report.status == "COMPENSATION_FAILED" and report.restored_entry_ids == ()


# -- capture rules -------------------------------------------------------------------------------


def test_size_cap_blocks_capture_and_default_is_fifty_megabytes(tmp_path: Path) -> None:
    default = SnapshotStore(tmp_path / "d", key=KEY, reflink=NO_REFLINK)
    assert default.max_bytes == 50 * 1024 * 1024
    assert default.ttl_seconds > 0

    h = _make(tmp_path, max_bytes=1024)
    path = tmp_path / "big.bin"
    path.write_bytes(b"x" * 1024)
    h.engine.capture_pre_state(h.target(path))  # exactly at the cap is allowed
    path.write_bytes(b"x" * 1025)
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(path))
    assert len(list(h.store.root.glob("*.pre"))) == 1, "only the in-cap capture left a blob"
    assert len(list(h.store.root.glob("*.meta"))) == 1


def test_post_state_over_cap_keeps_checksum_but_not_content(tmp_path: Path) -> None:
    h = _make(tmp_path, max_bytes=64)
    path = tmp_path / "grow.txt"
    path.write_bytes(b"small")
    entry = h.write_file(path, b"y" * 100)
    assert entry.post_checksum == sha256(b"y" * 100).hexdigest()
    assert h.engine.verify_and_restore_lifo(h.log).status == "COMPENSATED"
    assert path.read_bytes() == b"small"

    entry = h.write_file(path, b"z" * 100)
    path.write_bytes(b"w" * 100)
    report = h.engine.verify_and_restore_lifo([entry])
    assert report.status == "CONFLICT_STALE_STATE"
    assert "not retained" in (report.conflict_diff or "")


@pytest.mark.parametrize("bad", [0, -1, True, "5"])
def test_store_rejects_invalid_limits(tmp_path: Path, bad: Any) -> None:
    with pytest.raises(SnapshotError):
        SnapshotStore(tmp_path / "s", key=KEY, max_bytes=bad)
    with pytest.raises(SnapshotError):
        SnapshotStore(tmp_path / "t", key=KEY, ttl_seconds=bad)


def test_store_rejects_invalid_key(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError):
        SnapshotStore(tmp_path / "s", key=b"short")


def test_ttl_expiry_removes_blobs_and_leftovers(h: Harness, work: Path) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    old = h.write_file(path, b"y")
    path.write_bytes(b"x")
    h.clock.now += h.store.ttl_seconds - 10
    fresh = h.write_file(path, b"z")
    stray = h.store.root / ".tmp-deadbeef"
    stray.write_bytes(b"partial")
    os.utime(stray, (h.clock.now - h.store.ttl_seconds - 1,) * 2)
    orphan = h.store.root / f"{'e' * 64}.pre"
    orphan.write_bytes(b"orphan")
    os.utime(orphan, (h.clock.now - h.store.ttl_seconds - 1,) * 2)
    assert h.engine.expire_snapshots() == 0

    h.clock.now += 11
    assert h.engine.expire_snapshots() == 1
    assert not stray.exists() and not orphan.exists()
    names = {p.name for p in h.store.root.iterdir()}
    assert not any(name.startswith(str(old.pre_snapshot_ref)) for name in names)
    assert any(name.startswith(str(fresh.pre_snapshot_ref)) for name in names)

    assert h.engine.verify_and_restore_lifo([old]).status == "COMPENSATION_FAILED"
    path.write_bytes(b"z")
    assert h.engine.verify_and_restore_lifo([fresh]).status == "COMPENSATED"


def test_expiry_discards_an_unreadable_manifest_by_age(h: Harness, work: Path) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    entry = h.write_file(path, b"y")
    meta = h.store.root / f"{entry.pre_snapshot_ref}.meta"
    meta.write_bytes(b"garbage")
    os.utime(meta, (h.clock.now - h.store.ttl_seconds - 1,) * 2)
    assert h.engine.expire_snapshots() == 1


def test_capture_retry_reuses_snapshot_only_while_target_is_unchanged(
    h: Harness, work: Path
) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    target = h.target(path)
    first = h.engine.capture_pre_state(target)
    assert h.engine.capture_pre_state(target) == first

    path.write_bytes(b"already modified by the tool")
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(target)  # must never overwrite the real pre-state

    h.engine.compute_post_checksum(target)
    path.write_bytes(b"x")
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(target)  # post already recorded: the call has run


def test_post_checksum_requires_matching_capture(h: Harness, work: Path) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    target = h.target(path)
    with pytest.raises(SnapshotError):
        h.engine.compute_post_checksum(target)
    h.engine.capture_pre_state(target)
    elsewhere = replace_locator(target, work / "b.txt", h)
    with pytest.raises(SnapshotError):
        h.engine.compute_post_checksum(elsewhere)
    with pytest.raises(SnapshotError):
        h.engine.compute_post_checksum("x")  # type: ignore[arg-type]


def replace_locator(target: SnapshotTarget, path: Path, h: Harness) -> SnapshotTarget:
    return SnapshotTarget(SnapshotAuthorization(target.call), target.kind, str(path))


def test_unbound_or_mismatched_bindings_refuse_capture(h: Harness, work: Path) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(path, server="mail"))  # R4 binding
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(path, server="database"))  # fs target, sqlite binding
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(path, server="nobody"))  # registry has no binding
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state("target")  # type: ignore[arg-type]


def test_directories_and_symlinks_are_refused(h: Harness, work: Path) -> None:
    folder = work / "folder"
    folder.mkdir()
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(folder))

    real = work / "real.txt"
    real.write_bytes(b"x")
    link = work / "link.txt"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are unavailable here")
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(link))
    assert real.read_bytes() == b"x"


def test_restore_preserves_permission_bits_on_posix(h: Harness, work: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("POSIX permission bits")
    path = work / "a.txt"
    path.write_bytes(b"x")
    path.chmod(0o640)
    h.write_file(path, b"y")
    path.chmod(0o600)
    assert h.engine.verify_and_restore_lifo(h.log).status == "COMPENSATED"
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


# -- reflink ------------------------------------------------------------------------------------


def test_reflink_is_used_when_available_and_restores(tmp_path: Path) -> None:
    clones: list[tuple[str, str]] = []

    def fake_clone(source: str, destination: str) -> bool:
        clones.append((source, destination))
        Path(destination).write_bytes(Path(source).read_bytes())
        return True

    h = _make(tmp_path, reflink=fake_clone)
    path = tmp_path / "a.txt"
    path.write_bytes(b"cow")
    entry = h.write_file(path, b"changed")
    assert clones and entry.pre_checksum == sha256(b"cow").hexdigest()
    assert h.engine.verify_and_restore_lifo(h.log).status == "COMPENSATED"
    assert path.read_bytes() == b"cow"


def test_reflink_probe_reports_false_where_unsupported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    source = tmp_path / "s"
    source.write_bytes(b"x")
    assert store_module._reflink(str(source), str(tmp_path / "d")) is False
    assert not (tmp_path / "d").exists()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="FICLONE is Linux-only")
def test_linux_reflink_falls_back_cleanly_when_filesystem_cannot_clone(tmp_path: Path) -> None:
    source = tmp_path / "s"
    source.write_bytes(b"x")
    result = store_module._reflink(str(source), str(tmp_path / "d"))
    assert result is (tmp_path / "d").exists()


# -- sqlite --------------------------------------------------------------------------------------


@pytest.mark.parametrize("wal", [False, True])
def test_sqlite_write_is_undone_via_backup_api(h: Harness, work: Path, wal: bool) -> None:
    path = _db(work / "app.db", wal=wal)
    entry = h.write_db(path, "INSERT INTO notes (body) VALUES ('added by tool')")
    assert entry.pre_checksum != entry.post_checksum
    assert len(_rows(path)) == 2

    report = h.engine.verify_and_restore_lifo(h.log)

    assert report.status == "COMPENSATED"
    assert _rows(path) == [(1, "original")]
    assert not any(p.name.startswith(".stage-") for p in h.store.root.iterdir())


def test_sqlite_checksum_ignores_physical_layout_but_sees_content(h: Harness, work: Path) -> None:
    path = _db(work / "app.db")
    target = h.target(path, server="database", kind="sqlite")
    receipt = h.engine.capture_pre_state(target)
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("VACUUM")
    assert h.engine._backends["sqlite"].checksum(str(path)) == receipt.pre_checksum
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("UPDATE notes SET body = 'tampered'")
    assert h.engine._backends["sqlite"].checksum(str(path)) != receipt.pre_checksum


def test_sqlite_external_write_conflicts_with_text_diff(h: Harness, work: Path) -> None:
    path = _db(work / "app.db")
    h.write_db(path, "INSERT INTO notes (body) VALUES ('tool row')")
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("INSERT INTO notes (body) VALUES ('user row')")
    before = _rows(path)

    report = h.engine.verify_and_restore_lifo(h.log)

    assert report.status == "CONFLICT_STALE_STATE"
    assert _rows(path) == before
    diff = report.conflict_diff or ""
    assert "tool row" in diff and "user row" in diff and "app.db" not in diff


def test_sqlite_chained_writes_restore_to_the_original(h: Harness, work: Path) -> None:
    path = _db(work / "app.db")
    h.write_db(path, "INSERT INTO notes (body) VALUES ('two')")
    h.write_db(path, "UPDATE notes SET body = 'edited' WHERE id = 1")
    assert h.engine.verify_and_restore_lifo(h.log).status == "COMPENSATED"
    assert _rows(path) == [(1, "original")]


def test_unsafe_quiescence_refuses_to_snapshot_a_live_database(h: Harness, work: Path) -> None:
    path = _db(work / "app.db")
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(path, server="unsafe_db", kind="sqlite"))
    assert not [p for p in h.store.root.iterdir() if p.is_file()]
    assert len(_rows(path)) == 1


def test_sqlite_target_must_be_a_database_file(h: Harness, work: Path) -> None:
    fake = work / "fake.db"
    fake.write_bytes(b"not sqlite at all")
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(fake, server="database", kind="sqlite"))
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(work / "missing.db", server="database", kind="sqlite"))


def test_sqlite_post_state_over_cap_is_checksum_only(tmp_path: Path) -> None:
    h = _make(tmp_path, max_bytes=64 * 1024)
    path = _db(tmp_path / "app.db")
    entry = h.write_db(path, "INSERT INTO notes (body) VALUES (hex(randomblob(100000)))")
    assert entry.post_checksum and h.engine.verify_and_restore_lifo(h.log).status == "COMPENSATED"
    assert _rows(path) == [(1, "original")]


def test_sqlite_pre_state_over_cap_is_refused(tmp_path: Path) -> None:
    h = _make(tmp_path, max_bytes=8 * 1024)
    path = tmp_path / "big.db"
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)")
        conn.execute("INSERT INTO notes (body) VALUES (hex(randomblob(20000)))")
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(path, server="database", kind="sqlite"))


# -- key handling --------------------------------------------------------------------------------


class _FakeKeychain:
    def __init__(self, stored: str | None = None) -> None:
        self.values: dict[tuple[str, str], str] = {}
        self.stored = stored

    def get_password(self, service: str, username: str) -> str | None:
        return self.stored if self.stored is not None else self.values.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.values[(service, username)] = password


def test_key_is_enrolled_once_and_reused(monkeypatch: pytest.MonkeyPatch) -> None:
    chain = _FakeKeychain()
    monkeypatch.setattr(keys, "_get_keychain_backend", lambda: chain)
    first = keys.load_or_create_key()
    assert len(first) == 32 and keys.load_or_create_key() == first
    assert len(chain.values) == 1


@pytest.mark.parametrize("stored", ["!!not-base64!!", "c2hvcnQ="])
def test_corrupt_or_short_stored_key_fails_closed(
    monkeypatch: pytest.MonkeyPatch, stored: str
) -> None:
    monkeypatch.setattr(keys, "_get_keychain_backend", lambda: _FakeKeychain(stored))
    with pytest.raises(SnapshotError):
        keys.load_or_create_key()


def test_keychain_failure_and_env_overrides_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> Any:
        raise RuntimeError

    monkeypatch.setattr(keys, "_get_keychain_backend", broken)
    with pytest.raises(SnapshotError):
        keys.load_or_create_key()
    monkeypatch.undo()
    monkeypatch.setenv("KEYRING_PROPERTY_FOO", "x")
    with pytest.raises(SnapshotError):
        keys._get_keychain_backend()


def test_store_uses_the_keychain_key_when_none_is_injected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chain = _FakeKeychain()
    monkeypatch.setattr(keys, "_get_keychain_backend", lambda: chain)
    store = SnapshotStore(tmp_path / "s")
    assert store.ref_for("e") == SnapshotStore(tmp_path / "s").ref_for("e")
    assert store.ref_for("e") != store.ref_for("f")


def test_references_are_keyed_not_derivable_from_entry_ids(tmp_path: Path) -> None:
    one = SnapshotStore(tmp_path / "a", key=KEY)
    two = SnapshotStore(tmp_path / "b", key=bytes(reversed(KEY)))
    assert one.ref_for("entry-1") != two.ref_for("entry-1")
    assert one.ref_for("entry-1") != sha256(b"entry-1").hexdigest()
    with pytest.raises(SnapshotError):
        one.read_meta("../escape")


# -- error branches ------------------------------------------------------------------------------


def test_default_store_lives_under_the_runtime_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = tmp_path / "fresh" / ".cloak"
    monkeypatch.setattr(store_module, "RuntimePaths", lambda: RuntimePaths(profile))
    store = SnapshotStore(key=KEY)
    assert store.root == profile / "snapshots"
    _check_private(profile, directory=True)
    _check_private(store.root, directory=True)


def test_store_rejects_an_unusable_root(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_bytes(b"x")
    with pytest.raises(SnapshotError):
        SnapshotStore(blocker / "snapshots", key=KEY)


def test_reflinked_blob_is_verified_and_cap_checked(tmp_path: Path) -> None:
    growth = [b"+"]

    def clone(source: str, destination: str) -> bool:
        Path(destination).write_bytes(Path(source).read_bytes() + growth[0])
        return True

    h = _make(tmp_path, max_bytes=8, reflink=clone)
    path = tmp_path / "a.txt"
    path.write_bytes(b"12345678")  # source at the cap, clone one byte over
    with pytest.raises(SnapshotError):
        h.engine.capture_pre_state(h.target(path))
    assert not list(h.store.root.glob("*.pre"))

    growth[0] = b""
    path.write_bytes(b"1234")
    entry = h.write_file(path, b"abcd")
    blob = h.store.root / f"{entry.pre_snapshot_ref}.pre"
    blob.write_bytes(b"swapped!")  # reflink blobs have no AEAD, so the checksum must catch this
    assert h.engine.verify_and_restore_lifo(h.log).status == "COMPENSATION_FAILED"
    assert path.read_bytes() == b"abcd"


def test_restore_failure_to_an_unwritable_location_is_reported(
    h: Harness, work: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "sub"
    folder.mkdir()
    path = folder / "a.txt"
    path.write_bytes(b"x")
    entry = h.write_file(path, b"y")
    path.unlink()
    folder.rmdir()
    # The parent vanished along with the file: undo must report a conflict, never recreate it.
    assert h.engine.verify_and_restore_lifo([entry]).status == "CONFLICT_STALE_STATE"


def test_fs_backend_staging_rejects_inconsistent_records(h: Harness, work: Path) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    entry = h.write_file(path, b"y")
    backend = h.engine._backends["fs"]
    meta = h.engine._load(str(entry.pre_snapshot_ref))
    with pytest.raises(SnapshotError):
        backend.stage("f" * 64, "pre", meta.pre)  # no blob under that reference
    with pytest.raises(SnapshotError):
        backend.stage("f" * 64, "pre", replace(meta.pre, mode="none"))
    with pytest.raises(SnapshotError):
        backend.stage("f" * 64, "pre", replace(meta.pre, mode="absent"))  # checksum is not absent's
    assert backend.staged_text(backend.stage(str(entry.pre_snapshot_ref), "pre", meta.pre)) == "x"
    assert backend.current_text(str(work / "missing")) == ""
    assert backend.current_text(str(work)) is None  # a directory is never rendered


def test_text_rendering_refuses_binary_and_invalid_utf8() -> None:
    from cloakroom.snapshots.fs_backend import decode_text

    assert decode_text(b"plain") == "plain"
    assert decode_text(None) is None
    assert decode_text(b"a\x00b") is None
    assert decode_text(b"\xff\xfe") is None
    assert decode_text(b"x" * (256 * 1024 + 1)) is None


def test_post_capture_failure_degrades_to_checksum_only(
    h: Harness, work: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = work / "a.txt"
    path.write_bytes(b"x")
    target = h.target(path)
    receipt = h.engine.capture_pre_state(target)
    path.write_bytes(b"y")
    backend = h.engine._backends["fs"]
    real = backend.capture

    def refuse_post(*args: Any, **kwargs: Any) -> Any:
        if args[2] == "post":
            raise SnapshotError()
        return real(*args, **kwargs)

    monkeypatch.setattr(backend, "capture", refuse_post)
    post = h.engine.compute_post_checksum(target)
    assert post == sha256(b"y").hexdigest()
    entry = h.entry(target, receipt, post)
    assert h.engine.verify_and_restore_lifo([entry]).status == "COMPENSATED"
    assert path.read_bytes() == b"x"


def test_sqlite_staging_and_restore_reject_bad_inputs(h: Harness, work: Path) -> None:
    path = _db(work / "app.db")
    target = h.target(path, server="database", kind="sqlite")
    h.engine.capture_pre_state(target)
    backend = h.engine._backends["sqlite"]
    meta = h.engine._load(h.store.ref_for(target.call.entry_id))
    with pytest.raises(SnapshotError):
        backend.stage(h.store.ref_for(target.call.entry_id), "pre", replace(meta.pre, mode="none"))
    with pytest.raises(SnapshotError):
        backend.restore(str(path), Staged(), meta.pre)
    assert backend.staged_text(Staged()) is None
    assert backend.current_text(str(work / "missing.db")) is None
    # a snapshot whose content no longer matches its recorded logical checksum is not trusted
    with pytest.raises(SnapshotError):
        backend.stage(
            h.store.ref_for(target.call.entry_id), "pre", replace(meta.pre, checksum="0" * 64)
        )


def test_ledger_transition_ids_differ_from_the_capture_id_and_still_restore(
    h: Harness, work: Path
) -> None:
    """The real ledger gives every transition its own entry_id; binding uses the payload hash."""
    path = work / "a.txt"
    path.write_bytes(b"x")
    entry = h.write_file(path, b"y")
    committed = replace(entry, entry_id="ledger-committed-row")
    forged = replace(entry, entry_id="other-row", hydrated_payload_hash="9" * 64)
    missing = replace(entry, entry_id="third-row", hydrated_payload_hash=None)
    for bad in (forged, missing):
        assert h.engine.verify_and_restore_lifo([bad]).status == "COMPENSATION_FAILED"
    assert path.read_bytes() == b"y"
    report = h.engine.verify_and_restore_lifo([committed])
    assert report.status == "COMPENSATED"
    assert report.restored_entry_ids == ("ledger-committed-row",)
    assert path.read_bytes() == b"x"
