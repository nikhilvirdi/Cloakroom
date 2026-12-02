"""DriftWatch through the real pipeline: block writes on an unaccepted description change.

Decision (docs/DECISIONS.md, Stage 5 and follow-ups): when a tool's description changes and the
change is not high-severity, a tool that writes or sends (R2 to R4) is blocked until a person
accepts it, while a read-only tool stays callable and is flagged. A high-severity change is
quarantined and cannot be accepted in place. Accepting writes the new pin to ``mcp.lock.json``
and takes effect on the next call, with no restart.
"""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from harness.isolation import isolated_profile

from cloakroom.configuration.models import TimeoutProfile
from cloakroom.configuration.paths import RuntimePaths
from cloakroom.errors import ErrorCode, RegistryError
from cloakroom.gateway import ClientPool, RequestContext, ServerSpec
from cloakroom.gateway.daemon_lock import ensure_private_directory
from cloakroom.gateway.protocol import ProtocolError
from cloakroom.pipeline import Composed, InMemoryApprovals, PipelineConfig, compose_pipeline
from cloakroom.ports import CanonicalPayload
from cloakroom.ports.types import PinStatus
from cloakroom.registry.bindings import BindingsLoader
from cloakroom.registry.pinning import PinningEngine
from cloakroom.snapshots import SnapshotStore

REPO = Path(__file__).resolve().parents[2]
PACK = REPO / "packs" / "paperwork"
CORPUS = REPO / "data" / "synthetic" / "medical_bill"
SERVER = str(PACK / "documents" / "server.py")


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with isolated_profile(tmp_path, monkeypatch) as root:
        yield root


@dataclass
class Rig:
    paths: RuntimePaths
    composed: Composed
    documents: Path
    tmp_path: Path

    async def call(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        # A fresh session per call, so reading one tool never taints the next call.
        context = RequestContext(uuid4().hex, uuid4().hex, "driftwatch")
        return await self.composed.pipeline.call_tool(
            context, name, CanonicalPayload(arguments or {})
        )

    async def offered(self) -> set[str]:
        context = RequestContext(uuid4().hex, uuid4().hex, "driftwatch")
        listing = await self.composed.pipeline.list_tools(context)
        return {tool["name"] for tool in listing["tools"]}

    def drifts(self) -> dict[str, PinStatus]:
        return {
            f"{d.server_id}.{d.tool_name}": d.result.status
            for d in self.composed.pipeline.pin_drifts()
        }

    def lock(self) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(self.paths.mcp_lock.read_text(encoding="utf-8"))
        documents: dict[str, Any] = loaded["pins"]["documents"]
        return documents


async def _compose(paths: RuntimePaths, documents: Path) -> Composed:
    composed = compose_pipeline(
        paths,
        servers={"documents": ServerSpec(sys.executable, (SERVER, str(documents)))},
        approvals=InMemoryApprovals(),
        bindings_path=paths.tool_bindings,
        config=PipelineConfig(
            timeouts=TimeoutProfile(
                host_wait_seconds=5, approval_ttl_seconds=60, downstream_timeout_seconds=30
            ),
            snapshot_roots={"documents": documents},
        ),
        snapshot_store=SnapshotStore(paths.snapshots_dir, key=bytes(range(32))),
    )
    composed.pipeline.start()
    await composed.pool.list_tools("documents")
    return composed


async def _write_lock(paths: RuntimePaths, documents: Path) -> None:
    """Pin every tool as ``cloak init`` would, with these tools' pinned wording made older:

    * write_note (R2) and read_document (R0): the pinned text carries an extra word, so the
      live description adds nothing: a low-severity drift.
    * archive_document (R2): pinned as a three-word sentence, so the live one is a huge
      expansion: a high-severity drift.
    """
    probe = ClientPool({"documents": ServerSpec(sys.executable, (SERVER, str(documents)))})
    try:
        tools = await probe.list_tools("documents")
    finally:
        await probe.shutdown()
    loader, engine = BindingsLoader(paths.tool_bindings), PinningEngine()
    pins: dict[str, Any] = {}
    for tool in tools:
        name, description = tool["name"], str(tool.get("description") or "")
        older = {
            "write_note": description + " Legacy wording.",
            "read_document": description + " Legacy wording.",
            "archive_document": "Moves a file.",
        }.get(name, description)
        binding = loader.compute_binding_hash(loader.get_binding_record("documents", name))
        pins[name] = {
            "structural_hash": engine.compute_structural_hash(name, tool["inputSchema"], binding),
            "description_hash": engine.compute_description_hash(older, ()),
            "pin_version": 1,
            "description": engine.normalize_description(older, ()),
        }
    paths.mcp_lock.write_text(json.dumps({"pins": {"documents": pins}}), encoding="utf-8")


@asynccontextmanager
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    paths = RuntimePaths((tmp_path / "cloak").absolute())
    ensure_private_directory(paths.root)
    documents = tmp_path / "documents"
    shutil.copytree(CORPUS / "documents", documents)
    paths.tool_bindings.write_text((PACK / "bindings.yaml").read_text("utf-8"), encoding="utf-8")
    await _write_lock(paths, documents)
    composed = await _compose(paths, documents)
    try:
        yield Rig(paths, composed, documents, tmp_path)
    finally:
        await composed.aclose()


def _code(error: ProtocolError) -> str:
    return str(getattr(error.error_code, "value", error.error_code))


@pytest.mark.asyncio
async def test_a_changed_write_tool_is_blocked_while_a_changed_read_tool_stays_callable(
    profile: Path,
) -> None:
    async with rig(profile) as r:
        offered = await r.offered()
        assert "documents.list_documents" in offered, "an unchanged tool is offered"
        assert "documents.read_document" in offered, "a changed read-only tool stays offered"
        assert "documents.write_note" not in offered, "a changed write tool is not"
        assert "documents.archive_document" not in offered, "nor is a high-severity change"
        assert r.drifts() == {
            "documents.read_document": PinStatus.LOW_SEVERITY_DRIFT,
            "documents.write_note": PinStatus.LOW_SEVERITY_DRIFT,
            "documents.archive_document": PinStatus.QUARANTINED_SCHEMA_DRIFT,
        }, "all three are visible to the Control Room"

        read = await r.call("documents.read_document", {"path": "hospital_bill.txt"})
        assert read["isError"] is False

        with pytest.raises(ProtocolError) as blocked:
            await r.call("documents.write_note", {"filename": "n.txt", "content": "hello"})
        assert _code(blocked.value) == ErrorCode.QUARANTINED_SCHEMA_DRIFT.value
        assert not (r.documents / "n.txt").exists(), "nothing was dispatched"


@pytest.mark.asyncio
async def test_accepting_a_reviewed_change_persists_and_unblocks_at_once(profile: Path) -> None:
    async with rig(profile) as r:
        await r.offered()
        with pytest.raises(ProtocolError):
            await r.call("documents.write_note", {"filename": "n.txt", "content": "hello"})

        version = r.composed.registry.accept_pin("documents", "write_note", "person")
        assert version == "documents/write_note@v2"
        assert r.lock()["write_note"]["pin_version"] == 2
        assert r.lock()["write_note"]["approved_by"] == "person"

        assert "documents.write_note" in await r.offered(), "listed again without a restart"
        done = await r.call("documents.write_note", {"filename": "n.txt", "content": "hello"})
        assert done["isError"] is False and (r.documents / "n.txt").read_text() == "hello"
        assert "documents.write_note" not in r.drifts()
        assert r.drifts()["documents.read_document"] is PinStatus.LOW_SEVERITY_DRIFT, (
            "accepting one tool accepts only that tool"
        )


@pytest.mark.asyncio
async def test_a_high_severity_change_cannot_be_accepted_in_place(profile: Path) -> None:
    async with rig(profile) as r:
        await r.offered()
        with pytest.raises(RegistryError):
            r.composed.registry.accept_pin("documents", "archive_document", "person")
        with pytest.raises(ProtocolError) as blocked:
            await r.call("documents.archive_document", {"path": "hospital_bill.txt"})
        assert _code(blocked.value) == ErrorCode.QUARANTINED_SCHEMA_DRIFT.value
        assert (r.documents / "hospital_bill.txt").exists()


@pytest.mark.asyncio
async def test_an_accepted_pin_survives_a_restart_and_a_blocked_one_stays_blocked(
    profile: Path,
) -> None:
    async with rig(profile) as first:
        await first.offered()
        first.composed.registry.accept_pin("documents", "write_note", "person")
        paths, documents = first.paths, first.documents

    restarted = await _compose(paths, documents)
    try:
        context = RequestContext(uuid4().hex, uuid4().hex, "driftwatch")
        listing = await restarted.pipeline.list_tools(context)
        names = {tool["name"] for tool in listing["tools"]}
        assert "documents.write_note" in names
        assert "documents.archive_document" not in names
    finally:
        await restarted.aclose()
