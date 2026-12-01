"""SnapshotPort implementation: verified pre-state capture and strict LIFO undo."""

from __future__ import annotations

from dataclasses import dataclass
from hmac import compare_digest
from threading import RLock
from typing import Any, Literal, Protocol

from cloakroom.errors import SnapshotError
from cloakroom.ports.execution import PreparedCall, SnapshotTarget
from cloakroom.ports.registry import RegistryPort
from cloakroom.ports.types import (
    ReversibilityClass,
    RollbackReport,
    SnapshotReceipt,
    WalEntry,
    WalStatus,
)
from cloakroom.snapshots._types import Blob, Staged
from cloakroom.snapshots.diff import TargetConflict, build_conflict_diff
from cloakroom.snapshots.fs_backend import FsBackend
from cloakroom.snapshots.sqlite_backend import SqliteBackend
from cloakroom.snapshots.store import SnapshotStore

_META_VERSION = 1


class _Backend(Protocol):
    kind: str

    def checksum(self, locator: str) -> str: ...
    def capture(
        self, ref: str, locator: str, label: str, *, enforce_cap: bool, quiescence: str
    ) -> Blob: ...
    def stage(self, ref: str, label: str, blob: Blob) -> Staged: ...
    def restore(self, locator: str, staged: Staged, blob: Blob) -> None: ...
    def cleanup(self, staged: Staged) -> None: ...
    def staged_text(self, staged: Staged) -> str | None: ...
    def current_text(self, locator: str) -> str | None: ...


@dataclass(frozen=True, slots=True, repr=False)
class _Meta:
    entry_id: str
    payload_hash: str
    kind: Literal["fs", "sqlite"]
    locator: str
    quiescence: str
    created_at: float
    pre: Blob
    post: Blob | None

    def to_json(self) -> dict[str, Any]:
        return {
            "v": _META_VERSION,
            "entry_id": self.entry_id,
            "payload_hash": self.payload_hash,
            "kind": self.kind,
            "locator": self.locator,
            "quiescence": self.quiescence,
            "created_at": self.created_at,
            "pre": self.pre.to_json(),
            "post": None if self.post is None else self.post.to_json(),
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> _Meta:
        entry_id, payload_hash, kind = raw.get("entry_id"), raw.get("payload_hash"), raw.get("kind")
        locator, quiescence, created = (
            raw.get("locator"),
            raw.get("quiescence"),
            raw.get("created_at"),
        )
        post = raw.get("post")
        if (
            raw.get("v") != _META_VERSION
            or type(entry_id) is not str
            or type(payload_hash) is not str
            or kind not in ("fs", "sqlite")
            or type(locator) is not str
            or type(quiescence) is not str
            or not isinstance(created, int | float)
        ):
            raise SnapshotError() from None
        return cls(
            entry_id,
            payload_hash,
            kind,
            locator,
            quiescence,
            float(created),
            Blob.from_json(raw.get("pre")),
            None if post is None else Blob.from_json(post),
        )


@dataclass(slots=True, repr=False)
class _Step:
    entry: WalEntry
    ref: str
    meta: _Meta
    backend: _Backend
    staged: Staged | None = None


def _fail(restored: list[str]) -> RollbackReport:
    return RollbackReport("COMPENSATION_FAILED", tuple(restored))


class SnapshotEngine:
    """Capture pre-state for R2 calls and undo committed ones without clobbering newer work."""

    def __init__(self, registry: RegistryPort, store: SnapshotStore | None = None) -> None:
        self._registry = registry
        self._store = SnapshotStore() if store is None else store
        self._backends: dict[str, _Backend] = {
            "fs": FsBackend(self._store),
            "sqlite": SqliteBackend(self._store),
        }
        self._lock = RLock()

    # -- helpers ----------------------------------------------------------------------------------

    def _load(self, ref: str) -> _Meta:
        raw = self._store.read_meta(ref)
        if raw is None:
            raise SnapshotError() from None
        return _Meta.from_json(raw)

    def _bound_meta(self, target: SnapshotTarget) -> tuple[str, _Meta]:
        call = target.call
        ref = self._store.ref_for(call.entry_id)
        meta = self._load(ref)
        if (
            meta.entry_id != call.entry_id
            or meta.kind != target.kind
            or meta.locator != target.locator_for_snapshot()
            or not compare_digest(meta.payload_hash, call.hydrated_payload_hash)
        ):
            raise SnapshotError() from None
        return ref, meta

    # -- SnapshotPort -----------------------------------------------------------------------------

    def capture_pre_state(self, target: SnapshotTarget) -> SnapshotReceipt:
        """Seal the target's current state and bind the receipt to this call and payload."""
        try:
            if type(target) is not SnapshotTarget:
                raise SnapshotError() from None
            call = target.call
            request = call.request
            binding = self._registry.get_binding(request.server_id, request.tool_name)
            if (
                request.reversibility_class is not ReversibilityClass.R2
                or binding.r_class is not ReversibilityClass.R2
                or binding.snapshot_kind != target.kind
            ):
                raise SnapshotError() from None
            locator = target.locator_for_snapshot()
            backend = self._backends[target.kind]
            ref = self._store.ref_for(call.entry_id)
            with self._lock:
                existing = self._store.read_meta(ref)
                if existing is not None:
                    # A retry before dispatch may reuse the capture only if nothing has moved.
                    meta = _Meta.from_json(existing)
                    if (
                        meta.entry_id != call.entry_id
                        or meta.kind != target.kind
                        or meta.locator != locator
                        or meta.post is not None
                        or not compare_digest(meta.payload_hash, call.hydrated_payload_hash)
                        or not compare_digest(backend.checksum(locator), meta.pre.checksum)
                    ):
                        raise SnapshotError() from None
                    return self._receipt(ref, meta)
                blob = backend.capture(
                    ref, locator, "pre", enforce_cap=True, quiescence=binding.quiescence_model
                )
                meta = _Meta(
                    call.entry_id,
                    call.hydrated_payload_hash,
                    target.kind,
                    locator,
                    binding.quiescence_model,
                    self._store.now(),
                    blob,
                    None,
                )
                try:
                    self._store.write_meta(ref, meta.to_json())
                except SnapshotError:
                    self._store.remove(ref)
                    raise
                return self._receipt(ref, meta)
        except SnapshotError:
            raise
        except Exception:
            raise SnapshotError() from None

    @staticmethod
    def _receipt(ref: str, meta: _Meta) -> SnapshotReceipt:
        return SnapshotReceipt(ref, meta.pre.checksum, meta.kind, meta.entry_id, meta.payload_hash)

    def compute_post_checksum(self, target: SnapshotTarget) -> str:
        """Checksum the target after execution and retain its post-state for conflict diffs."""
        try:
            if type(target) is not SnapshotTarget:
                raise SnapshotError() from None
            with self._lock:
                ref, meta = self._bound_meta(target)
                backend = self._backends[meta.kind]
                try:
                    post = backend.capture(
                        ref,
                        meta.locator,
                        "post",
                        enforce_cap=False,
                        quiescence=meta.quiescence,
                    )
                except SnapshotError:
                    post = Blob(backend.checksum(meta.locator), "none", 0)
                self._store.write_meta(
                    ref,
                    _Meta(
                        meta.entry_id,
                        meta.payload_hash,
                        meta.kind,
                        meta.locator,
                        meta.quiescence,
                        meta.created_at,
                        meta.pre,
                        post,
                    ).to_json(),
                )
                return post.checksum
        except SnapshotError:
            raise
        except Exception:
            raise SnapshotError() from None

    def verify_receipt(self, call: PreparedCall, receipt: SnapshotReceipt) -> bool:
        """Ledger hook: accept only a receipt this store issued for exactly this call."""
        try:
            if type(call) is not PreparedCall or type(receipt) is not SnapshotReceipt:
                return False
            ref = self._store.ref_for(call.entry_id)
            with self._lock:
                meta = self._load(ref)
            return (
                receipt.pre_snapshot_ref == ref
                and receipt.entry_id == call.entry_id == meta.entry_id
                and receipt.snapshot_kind == meta.kind
                and receipt.hydrated_payload_hash is not None
                and compare_digest(receipt.hydrated_payload_hash, call.hydrated_payload_hash)
                and compare_digest(receipt.hydrated_payload_hash, meta.payload_hash)
                and compare_digest(receipt.pre_checksum, meta.pre.checksum)
                and meta.post is None
            )
        except Exception:
            return False

    def verify_and_restore_lifo(self, entries: list[WalEntry]) -> RollbackReport:
        """Undo committed R2 writes newest-first, or change nothing at all.

        Every target must still equal the checksum recorded right after its write. Any
        difference aborts before the first byte is touched and reports all three states.
        """
        with self._lock:
            try:
                return self._undo(entries)
            except Exception:
                return _fail([])

    def expire_snapshots(self) -> int:
        with self._lock:
            return self._store.expire()

    # -- undo -------------------------------------------------------------------------------------

    def _plan(self, entries: list[WalEntry]) -> list[_Step]:
        if type(entries) is not list or any(type(entry) is not WalEntry for entry in entries):
            raise SnapshotError() from None
        latest: dict[str, WalEntry] = {}
        for entry in entries:
            known = latest.get(entry.entry_id)
            if known is None or entry.seq_no > known.seq_no:
                latest[entry.entry_id] = entry
        steps: list[_Step] = []
        for entry in sorted(latest.values(), key=lambda item: item.seq_no, reverse=True):
            if entry.pre_snapshot_ref is None:
                if entry.reversibility_class is ReversibilityClass.R2 and (
                    entry.status in (WalStatus.COMMITTED, WalStatus.UNCERTAIN)
                ):
                    raise SnapshotError() from None
                continue
            if entry.status is WalStatus.UNCERTAIN:
                raise SnapshotError() from None
            if entry.status is not WalStatus.COMMITTED:
                continue
            if entry.pre_checksum is None or entry.post_checksum is None:
                raise SnapshotError() from None
            ref = entry.pre_snapshot_ref
            # Each ledger transition has its own entry_id, so the manifest is bound to the
            # signed record by what the ledger kept from dispatch: payload hash and pre-state.
            meta = self._load(ref)
            if (
                entry.hydrated_payload_hash is None
                or not compare_digest(meta.payload_hash, entry.hydrated_payload_hash)
                or not compare_digest(meta.pre.checksum, entry.pre_checksum)
            ):
                raise SnapshotError() from None
            steps.append(_Step(entry, ref, meta, self._backends[meta.kind]))
        return steps

    def _undo(self, entries: list[WalEntry]) -> RollbackReport:
        steps = self._plan(entries)
        if not steps:
            return RollbackReport(
                "COMPENSATED",
                (),
                None,
                "[CLOAKROOM ROLLBACK NOTICE] No committed snapshot-backed actions needed undoing.",
            )

        conflicts = self._find_conflicts(steps)
        if conflicts:
            return RollbackReport("CONFLICT_STALE_STATE", (), build_conflict_diff(conflicts), None)

        restored: list[str] = []
        try:
            for step in steps:
                step.staged = step.backend.stage(step.ref, "pre", step.meta.pre)
            for step in steps:
                assert step.staged is not None
                step.backend.restore(step.meta.locator, step.staged, step.meta.pre)
                after = step.backend.checksum(step.meta.locator)
                assert step.entry.pre_checksum is not None
                if not compare_digest(after, step.entry.pre_checksum):
                    return _fail(restored)
                restored.append(step.entry.entry_id)
        except Exception:
            return _fail(restored)
        finally:
            for step in steps:
                if step.staged is not None:
                    step.backend.cleanup(step.staged)

        for step in steps:
            self._store.remove(step.ref)
        return RollbackReport("COMPENSATED", tuple(restored), None, self._notice(steps))

    def _find_conflicts(self, steps: list[_Step]) -> list[TargetConflict]:
        """Verify every target before any write; ``expected`` follows the planned restores."""
        expected: dict[str, str] = {}
        observed: dict[str, str] = {}
        conflicts: list[TargetConflict] = []
        for step in steps:
            locator, backend = step.meta.locator, step.backend
            if locator not in observed:
                observed[locator] = backend.checksum(locator)
            want = expected.get(locator, observed[locator])
            assert step.entry.post_checksum is not None and step.entry.pre_checksum is not None
            if not compare_digest(want, step.entry.post_checksum):
                conflicts.append(
                    TargetConflict(
                        step.entry.entry_id,
                        step.entry.tool_id,
                        step.meta.kind,
                        locator,
                        step.entry.pre_checksum,
                        step.entry.post_checksum,
                        observed[locator],
                        self._text(step, "pre", step.meta.pre),
                        self._text(step, "post", step.meta.post),
                        backend.current_text(locator),
                    )
                )
            expected[locator] = step.entry.pre_checksum
        return conflicts

    @staticmethod
    def _text(step: _Step, label: str, blob: Blob | None) -> str | None:
        if blob is None or (not blob.stored and blob.mode != "absent"):
            return None
        staged = None
        try:
            staged = step.backend.stage(step.ref, label, blob)
            return step.backend.staged_text(staged)
        except SnapshotError:
            return None
        finally:
            if staged is not None:
                step.backend.cleanup(staged)

    @staticmethod
    def _notice(steps: list[_Step]) -> str:
        listed = "; ".join(
            f"{number}) {step.entry.tool_id} (entry {step.entry.entry_id})"
            for number, step in enumerate(steps, start=1)
        )
        return (
            f"[CLOAKROOM ROLLBACK NOTICE] {len(steps)} earlier action(s) were undone, newest "
            f"first, and their effects no longer apply: {listed}. Treat any state you derived "
            "from them as stale."
        )
