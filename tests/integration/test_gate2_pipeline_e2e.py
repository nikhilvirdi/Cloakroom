"""Gate 2: the nine-stage pipeline behind a real cloakd, driven by the scripted host.

The host speaks MCP over stdio to ``cloak serve`` (the shim), which reaches an in-process
``CloakDaemon`` running the real pipeline: registry, policy, snapshots, vault, ledger, cloak
engine, and the gateway client pool in front of the reference ``documents`` server.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import sys
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from harness.scripted_host import ScriptedHost

from cloakroom.configuration.models import TimeoutProfile
from cloakroom.configuration.paths import RuntimePaths
from cloakroom.gateway import CloakDaemon, RequestContext, ServerSpec
from cloakroom.gateway.daemon_lock import ensure_private_directory
from cloakroom.ledger import LedgerStore, signing
from cloakroom.pipeline import (
    Composed,
    InMemoryApprovals,
    PipelineConfig,
    compose_pipeline,
)
from cloakroom.ports import CanonicalPayload, DispatchAuthorization
from cloakroom.registry import Registry
from cloakroom.snapshots import SnapshotStore
from cloakroom.vault import _keychain, storage

REPO = Path(__file__).resolve().parents[2]
PRIVATE_EMAIL = "jane.doe@example.test"
BILL = f"Balance due 100. Contact {PRIVATE_EMAIL} about the account.\n"
BINDINGS = """
servers:
  documents:
    tools:
      read_document: {r_class: R0, sink_class: LOCAL_CLOSED}
      list_documents: {r_class: R0, sink_class: OPEN_WORLD}
      write_note:
        r_class: R2
        sink_class: LOCAL_CLOSED
        snapshot_kind: fs
        snapshot_target: "$.filename"
        quiescence_model: between_calls
      archive_document:
        r_class: R2
        sink_class: LOCAL_CLOSED
        snapshot_kind: fs
        snapshot_target: "$.path"
        quiescence_model: between_calls
"""


# -- fixtures -------------------------------------------------------------------------------------


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Isolate the vault and ledger signing key from the developer's real keychain."""
    monkeypatch.setattr(storage, "_profile_directory", lambda: tmp_path / "vault")
    if sys.platform == "win32":
        prefix = f"cloakroom.test.{uuid4().hex}."
        monkeypatch.setattr(_keychain, "_SERVICE", prefix + "vault")
        monkeypatch.setattr(signing, "_LEDGER_KEYCHAIN_SERVICE", prefix + "ledger")
        monkeypatch.setattr(signing, "_SIGNING_KEY", None)
        credentials = import_module("win32cred")
        try:
            yield tmp_path
        finally:
            for record in credentials.CredEnumerate(prefix + "*", 0):
                credentials.CredDelete(record["TargetName"], record["Type"], 0)
        return

    keys: dict[str, str] = {}

    class Keychain:
        def get_password(self, _service: str, username: str) -> str | None:
            return keys.get(username)

        def set_password(self, _service: str, username: str, password: str) -> None:
            keys[username] = password

        def delete_password(self, _service: str, username: str) -> None:
            del keys[username]

    monkeypatch.setattr(_keychain, "_native_backend", Keychain)
    monkeypatch.setattr(
        signing, "_SIGNING_KEY", Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
    )
    yield tmp_path


class Killed(BaseException):
    """Stands in for ``kill -9``: not an Exception, so no handler in the pipeline can run."""


class CountingDispatcher:
    """Counts every downstream tools/call that actually reaches the pool."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[str] = []
        self.crash = False

    async def list_tools(self, server_id: str) -> list[dict[str, Any]]:
        return await self.inner.list_tools(server_id)  # type: ignore[no-any-return]

    async def call_tool(
        self,
        authorization: DispatchAuthorization,
        hydrated_args: CanonicalPayload,
        timeout_s: float,
    ) -> dict[str, Any]:
        request = authorization.request.call.request
        self.calls.append(f"{request.server_id}.{request.tool_name}")
        if self.crash:
            raise Killed
        return await self.inner.call_tool(authorization, hydrated_args, timeout_s)  # type: ignore[no-any-return]

    async def read_resource(self, server_id: str, uri: str, timeout_s: float) -> dict[str, Any]:
        return await self.inner.read_resource(server_id, uri, timeout_s)  # type: ignore[no-any-return]

    async def shutdown(self) -> None:
        await self.inner.shutdown()


@dataclass
class Rig:
    paths: RuntimePaths
    workspace: Path
    composed: Composed
    counter: CountingDispatcher
    approvals: InMemoryApprovals
    host: ScriptedHost | None

    def statuses(self) -> dict[str, str]:
        """Latest ledger status per request entry."""
        with closing(sqlite3.connect(self.paths.ledger_db)) as conn:
            rows = conn.execute(
                "SELECT COALESCE(request_entry_id, entry_id), status FROM wal_entries "
                "ORDER BY seq_no"
            ).fetchall()
        return dict(rows)

    async def call(self, name: str, arguments: dict[str, Any] | None = None, **kw: Any) -> Any:
        assert self.host is not None
        return await self.host.call_tool(name, arguments, **kw)


def _write_pins(paths: RuntimePaths) -> None:
    """Pin ``archive_document`` to a schema the real server does not have (Tier-1 drift)."""
    stale = {"structural_hash": "0" * 64, "description_hash": "1" * 64, "pin_version": 1}
    paths.mcp_lock.write_text(
        json.dumps({"pins": {"documents": {"archive_document": stale}}}), encoding="utf-8"
    )


@asynccontextmanager
async def rig(tmp_path: Path, *, with_host: bool = True) -> AsyncIterator[Rig]:
    paths = RuntimePaths((tmp_path / "cloak").absolute())
    ensure_private_directory(paths.root)
    workspace = tmp_path / "documents"
    workspace.mkdir()
    (workspace / "bill.txt").write_text(BILL, encoding="utf-8")
    (workspace / "plain.txt").write_text("nothing private here\n", encoding="utf-8")
    paths.tool_bindings.write_text(BINDINGS, encoding="utf-8")
    _write_pins(paths)
    approvals = InMemoryApprovals()
    counters: list[CountingDispatcher] = []

    def wrap(pool: Any) -> CountingDispatcher:
        counters.append(CountingDispatcher(pool))
        return counters[0]

    spec = ServerSpec(
        sys.executable,
        ("-m", "packs.paperwork.documents.server", str(workspace)),
        cwd=str(REPO),
        env={"PYTHONPATH": str(REPO)},
    )
    composed = compose_pipeline(
        paths,
        servers={"documents": spec},
        approvals=approvals,
        bindings_path=paths.tool_bindings,
        config=PipelineConfig(
            timeouts=TimeoutProfile(
                host_wait_seconds=1, approval_ttl_seconds=60, downstream_timeout_seconds=30
            ),
            snapshot_roots={"documents": workspace},
            approval_poll_seconds=0.1,
        ),
        snapshot_store=SnapshotStore(paths.snapshots_dir, key=bytes(range(32))),
        wrap_dispatcher=wrap,
    )
    daemon = CloakDaemon(paths, composed.pipeline)
    host: ScriptedHost | None = None
    try:
        composed.pipeline.start()
        await daemon.start()
        await composed.pool.list_tools("documents")  # pay the server start-up cost up front
        if with_host:
            host = ScriptedHost(
                sys.executable,
                "-m",
                "cloakroom.gateway.serve",
                "--root",
                str(paths.root),
                "--host",
                "gate2",
                cwd=str(REPO),
            )
            await host.__aenter__()
            async with asyncio.timeout(60):
                while not daemon.session_ids:
                    await asyncio.sleep(0.05)
            await host.initialize()
        yield Rig(paths, workspace, composed, counters[0], approvals, host)
    finally:
        if host is not None:
            await host.__aexit__(None, None, None)
        await daemon.stop()
        await composed.aclose()


async def _settled(r: Rig, approval_id: str, *, wait: float = 20.0) -> dict[str, Any]:
    """Poll inspect_status until the gateway has finished (or refused) the deferred call."""
    async with asyncio.timeout(wait):
        while True:
            status = (await r.call("inspect_status", {"id": approval_id}))["structuredContent"]
            if status["status"] not in {"AWAITING_APPROVAL", "APPROVED", "DISPATCHED"}:
                return dict(status)
            await asyncio.sleep(0.1)


def _handles(result: Any) -> list[str]:
    return re.findall(r"\[[A-Z_]+_\d+\]", json.dumps(result))


def _error_code(result: Any) -> str:
    return str(result["error"]["data"]["code"])


def _text(result: Any) -> str:
    return "\n".join(item["text"] for item in result["content"] if item["type"] == "text")


# -- scenario 1: structural quarantine --------------------------------------------------------------


@pytest.mark.asyncio
async def test_structural_pin_drift_quarantines_the_tool_with_zero_dispatch(profile: Path) -> None:
    async with rig(profile) as r:
        assert r.host is not None
        names = {tool["name"] for tool in await r.host.list_tools()}
        assert "documents.write_note" in names and "documents.read_document" in names
        assert "documents.archive_document" not in names, "quarantined tools are not offered"
        assert {"tx_begin", "tx_undo", "inspect_status"} <= names

        result = await r.call("documents.archive_document", {"path": "bill.txt"})
        assert _error_code(result) == "QUARANTINED_SCHEMA_DRIFT"
        assert r.counter.calls == [] and (r.workspace / "bill.txt").exists()
        assert not (r.workspace / "archive").exists()


# -- scenario 2: forged handles ---------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("forged", ["[EMAIL_999]", "[ACCT_1]", "[SECRET_7] and [PERSON_2]"])
async def test_forged_or_unissued_handles_never_reach_the_downstream_server(
    profile: Path, forged: str
) -> None:
    async with rig(profile) as r:
        result = await r.call("documents.write_note", {"filename": "x.txt", "content": forged})
        assert _error_code(result) == "UNKNOWN_HANDLE"
        assert result["error"]["message"] == "Unknown handle."
        assert r.counter.calls == [] and not (r.workspace / "x.txt").exists()
        assert set(r.statuses().values()) == {"DENIED"}


# -- scenario 3: untrusted R2 write needs approval ----------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("approve", [True, False])
async def test_untrusted_r2_write_waits_for_approval_bound_to_the_exact_payload(
    profile: Path, approve: bool
) -> None:
    async with rig(profile) as r:
        read = await r.call("documents.read_document", {"path": "bill.txt"})
        assert PRIVATE_EMAIL not in json.dumps(read), "the host only ever sees handles"
        (token,) = {t for t in _handles(read) if t.startswith("[EMAIL_")}
        assert r.counter.calls == ["documents.read_document"]

        write_args = {"filename": "summary.txt", "content": f"Copied {token}"}
        pending = await r.call("documents.write_note", write_args, req_id="write-1")
        assert pending["isError"] is True
        assert pending["structuredContent"]["code"] == "PENDING_APPROVAL"
        approval_id = pending["structuredContent"]["approval_id"]
        assert r.counter.calls == ["documents.read_document"], "challenged, not dispatched"
        assert not (r.workspace / "summary.txt").exists()
        challenge, preview = r.approvals.challenges[approval_id]
        assert challenge.call.hydrated_payload_hash == preview.hydrated_payload_hash
        assert (await r.call("inspect_status", {"id": approval_id}))["structuredContent"][
            "status"
        ] == "AWAITING_APPROVAL"

        # The host asking again while it waits joins the same approval; nothing new is raised.
        repeat = await r.call("documents.write_note", write_args, req_id="write-1")
        assert repeat["structuredContent"]["approval_id"] == approval_id
        assert list(r.approvals.challenges) == [approval_id]

        (r.approvals.approve if approve else r.approvals.deny)(approval_id)
        final = await _settled(r, approval_id)
        if approve:
            assert final["status"] == "COMMITTED"
            written = (r.workspace / "summary.txt").read_text(encoding="utf-8")
            assert written == f"Copied {PRIVATE_EMAIL}", "the exact hydrated bytes were sent"
            assert r.counter.calls[-1] == "documents.write_note"
            assert PRIVATE_EMAIL not in json.dumps(final), "the retained result is cloaked"
            assert final["result"]["isError"] is False
        else:
            assert final["status"] == "DENIED" and "result" not in final
            assert not (r.workspace / "summary.txt").exists()
            assert r.counter.calls == ["documents.read_document"]


# -- scenario 4: confidential data to an open-world sink ----------------------------------------------


@pytest.mark.asyncio
async def test_r0_to_open_world_with_confidential_handle_is_a_hard_deny(profile: Path) -> None:
    async with rig(profile) as r:
        read = await r.call("documents.read_document", {"path": "bill.txt"})
        (token,) = {t for t in _handles(read) if t.startswith("[EMAIL_")}
        before = list(r.counter.calls)

        result = await r.call("documents.list_documents", {"pattern": token})
        assert _error_code(result) == "POLICY_BLOCKED"
        assert r.counter.calls == before, "the exfiltration attempt never left the gateway"


# -- scenarios 5-7: verified undo, conflict, rollback notice -------------------------------------------


@pytest.mark.asyncio
async def test_lifo_undo_restores_original_bytes_and_notice_arrives_on_next_response(
    profile: Path,
) -> None:
    async with rig(profile) as r:
        original = b"original contents\n"
        (r.workspace / "note.txt").write_bytes(original)

        await r.call("tx_begin")
        first = await r.call("documents.write_note", {"filename": "note.txt", "content": "v2\n"})
        second = await r.call("documents.write_note", {"filename": "new.txt", "content": "made\n"})
        assert first["isError"] is False and second["isError"] is False
        assert (r.workspace / "note.txt").read_text() == "v2\n"
        assert (r.workspace / "new.txt").exists()

        undone = await r.call("tx_undo")
        assert undone["isError"] is False and undone["structuredContent"]["status"] == "COMPENSATED"
        assert (r.workspace / "note.txt").read_bytes() == original
        assert not (r.workspace / "new.txt").exists(), "a file the tool created is removed"
        assert list(r.statuses().values()).count("COMPENSATED") == 2

        # Scenario 7: the model learns of the rollback exactly once, on its next tool response.
        after = await r.call("documents.read_document", {"path": "plain.txt"})
        assert _text(after).startswith(
            "[CLOAKROOM ROLLBACK NOTICE] 2 earlier action(s) were undone"
        )
        again = await r.call("documents.read_document", {"path": "plain.txt"})
        assert "ROLLBACK NOTICE" not in _text(again)
        assert r.statuses() and r.composed.ledger.verify_chain() == (True, None)


@pytest.mark.asyncio
async def test_external_edit_before_undo_conflicts_with_zero_clobbering(profile: Path) -> None:
    async with rig(profile) as r:
        target = r.workspace / "note.txt"
        target.write_text("original\n", encoding="utf-8")
        tx = (await r.call("tx_begin"))["structuredContent"]["tx_id"]
        await r.call("documents.write_note", {"filename": "note.txt", "content": "by the tool\n"})
        target.write_text("by the tool\nand then typed by the user\n", encoding="utf-8")
        edited = target.read_bytes()

        conflict = await r.call("tx_undo")
        assert conflict["isError"] is True
        assert conflict["structuredContent"]["code"] == "CONFLICT_STALE_STATE"
        assert target.read_bytes() == edited, "0% clobbering"
        assert "COMPENSATED" not in r.statuses().values()

        assert r.host is not None
        diff_uri = conflict["structuredContent"]["diff"]
        assert diff_uri == f"cloak://tx/{tx}/diff"
        diff = (await r.host.read_resource(diff_uri))["contents"][0]["text"]
        assert (
            "CONFLICT_STALE_STATE" in diff and "pre -> post" in diff and "post -> current" in diff
        )
        assert "typed by the user" in diff
        assert str(r.workspace) not in diff and "note.txt" not in diff, "no raw paths"

        # The user reverts their edit by hand; the same undo can now be retried and succeeds.
        target.write_text("by the tool\n", encoding="utf-8")
        retried = await r.call("tx_undo", {"tx_id": tx})
        assert retried["structuredContent"]["status"] == "COMPENSATED"
        assert target.read_text(encoding="utf-8") == "original\n"


# -- scenario 8: crash recovery -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_crash_after_durable_dispatch_recovers_as_uncertain_without_resending(
    profile: Path,
) -> None:
    async with rig(profile, with_host=False) as r:
        pipeline = r.composed.pipeline
        session = "crash-session"
        ctx = RequestContext(session, "crash-1", "gate2")
        args = CanonicalPayload({"filename": "half.txt", "content": "maybe written\n"})

        r.counter.crash = True
        with pytest.raises(Killed):
            await pipeline.call_tool(ctx, "documents.write_note", args)
        assert r.counter.calls == ["documents.write_note"]
        assert list(r.statuses().values()) == ["DISPATCHED"], "the DISPATCHED flush survived"

        # A fresh process opens the same ledger and recovers before serving anything.
        restarted = LedgerStore(r.paths.ledger_db)
        recovered = restarted.recover_on_startup()
        assert [entry.status.value for entry in recovered] == ["UNCERTAIN"]
        assert list(r.statuses().values()) == ["UNCERTAIN"]
        assert r.counter.calls == ["documents.write_note"], "startup resent nothing"

        # The host retrying the same call is told the outcome is unknown, never silently re-run.
        r.counter.crash = False
        with pytest.raises(Exception) as retry:
            await pipeline.call_tool(ctx, "documents.write_note", args)
        assert getattr(retry.value, "error_code", None) is not None
        assert str(retry.value.error_code) == "UNCERTAIN_OUTCOME"  # type: ignore[attr-defined]
        assert r.counter.calls == ["documents.write_note"], "no blind retry of an R2 write"
        assert restarted.verify_chain() == (True, None)


# -- additional pipeline behaviour -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_tx_begin_never_resets_taint(profile: Path) -> None:
    async with rig(profile) as r:
        await r.call("documents.read_document", {"path": "plain.txt"})
        await r.call("tx_begin")
        result = await r.call("documents.write_note", {"filename": "n.txt", "content": "hello"})
        assert result["structuredContent"]["code"] == "PENDING_APPROVAL"
        assert not (r.workspace / "n.txt").exists()


@pytest.mark.asyncio
async def test_repeating_a_committed_write_returns_the_receipt_not_a_second_write(
    profile: Path,
) -> None:
    async with rig(profile) as r:
        args = {"filename": "once.txt", "content": "one\n"}
        assert (await r.call("documents.write_note", args))["isError"] is False
        repeat = await r.call("documents.write_note", args)
        assert _error_code(repeat) == "DUPLICATE_OF_RECEIPT"
        assert r.counter.calls == ["documents.write_note"]


@pytest.mark.asyncio
async def test_downstream_failure_is_recorded_failed_and_never_compensated(profile: Path) -> None:
    async with rig(profile) as r:
        result = await r.call("documents.write_note", {"filename": "a/b.txt", "content": "x"})
        assert result["isError"] is True and not (r.workspace / "a").exists()
        assert list(r.statuses().values()) == ["FAILED"]
        undone = await r.call("tx_undo")
        assert undone["structuredContent"]["status"] == "NOTHING_TO_UNDO"
        assert list(r.statuses().values()) == ["FAILED"], "a failed call has nothing to undo"


@pytest.mark.asyncio
async def test_unknown_tools_resources_and_ids_fail_closed(profile: Path) -> None:
    async with rig(profile) as r:
        assert r.host is not None
        for name in ("documents.nope", "elsewhere.read", "no_server_prefix"):
            assert (await r.call(name, {}))["error"]["code"] == -32602
        for uri in (f"cloak://tx/{'0' * 32}/diff", "file:///etc/passwd", "cloak://res/nobody/x"):
            with pytest.raises(RuntimeError):
                await r.host.read_resource(uri)
        status = await r.call("inspect_status", {"id": "never-issued"})
        assert status["structuredContent"]["status"] == "UNKNOWN"
        assert r.counter.calls == []


# -- undo history lives in the ledger ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_undo_works_after_a_daemon_restart_and_stays_inside_its_session(
    profile: Path,
) -> None:
    async with rig(profile, with_host=False) as r:
        pipeline = r.composed.pipeline
        ctx = RequestContext("session-a", "w-1", "gate2")
        target = r.workspace / "note.txt"
        target.write_text("original\n", encoding="utf-8")
        tx = (await pipeline.call_tool(ctx, "tx_begin", CanonicalPayload({})))["structuredContent"][
            "tx_id"
        ]
        write = CanonicalPayload({"filename": "note.txt", "content": "changed\n"})
        await pipeline.call_tool(ctx, "documents.write_note", write)
        assert target.read_text(encoding="utf-8") == "changed\n"

        pipeline._sessions.clear()  # a restarted daemon has no in-memory history at all
        undo = CanonicalPayload({"tx_id": tx})
        stranger = RequestContext("session-b", "u-0", "gate2")
        refused = await pipeline.call_tool(stranger, "tx_undo", undo)
        assert refused["structuredContent"]["status"] == "NOTHING_TO_UNDO"
        assert target.read_text(encoding="utf-8") == "changed\n", "another session undid nothing"

        undone = await pipeline.call_tool(
            RequestContext("session-a", "u-1", "gate2"), "tx_undo", undo
        )
        assert undone["structuredContent"]["status"] == "COMPENSATED"
        assert target.read_text(encoding="utf-8") == "original\n"
        assert list(r.statuses().values()) == ["COMPENSATED"]


# -- approvals outlive vault revisions ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_approval_stays_valid_when_other_calls_change_the_vault_while_it_waits(
    profile: Path,
) -> None:
    async with rig(profile) as r:
        (r.workspace / "other.txt").write_text(
            "Reach second.person@example.test\n", encoding="utf-8"
        )
        read = await r.call("documents.read_document", {"path": "bill.txt"})
        (token,) = {t for t in _handles(read) if t.startswith("[EMAIL_")}
        args = {"filename": "summary.txt", "content": f"Copied {token}"}
        pending = await r.call("documents.write_note", args, req_id="w-1")
        approval_id = pending["structuredContent"]["approval_id"]

        # Another host's call mints a brand-new handle while the approval waits, so the
        # vault revision the approval was prepared against is no longer current.
        revision = r.composed.pipeline._vault.current_state()  # type: ignore[attr-defined]
        other = await r.composed.pipeline.call_tool(
            RequestContext("another-session", "o-1", "gate2"),
            "documents.read_document",
            CanonicalPayload({"path": "other.txt"}),
        )
        assert any(t != token for t in _handles(other))
        assert r.composed.pipeline._vault._storage.current_revision() != revision  # type: ignore[attr-defined]

        r.approvals.approve(approval_id)
        assert (await _settled(r, approval_id))["status"] == "COMMITTED"
        assert (r.workspace / "summary.txt").read_text(
            encoding="utf-8"
        ) == f"Copied {PRIVATE_EMAIL}"
        assert "FAILED" not in r.statuses().values()


# -- deferred approvals survive a restart ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_pending_approval_is_resumed_after_a_restart_and_run_once_approved(
    profile: Path,
) -> None:
    async with rig(profile, with_host=False) as r:
        pipeline = r.composed.pipeline
        ctx = RequestContext("session-a", "w-1", "gate2")
        read = await pipeline.call_tool(
            ctx, "documents.read_document", CanonicalPayload({"path": "bill.txt"})
        )
        (token,) = {t for t in _handles(read) if t.startswith("[EMAIL_")}
        args = CanonicalPayload({"filename": "summary.txt", "content": f"Copied {token}"})
        pending = await pipeline.call_tool(ctx, "documents.write_note", args)
        approval_id = pending["structuredContent"]["approval_id"]
        assert not (r.workspace / "summary.txt").exists()

        # The daemon dies: every in-memory task, session, and tool cache is gone.
        await pipeline.close()
        pipeline._sessions.clear()
        pipeline._tools.clear()
        pipeline._listed.clear()
        assert pipeline._deferred == {}
        reopened = InMemoryApprovals()
        pipeline._approvals = reopened

        assert await pipeline.resume() == 1
        assert await pipeline.resume() == 0, "an approval already being awaited is not duplicated"
        await asyncio.sleep(0.3)
        assert list(reopened.challenges) == [approval_id], "the operator can see it again"
        assert not (r.workspace / "summary.txt").exists(), "resuming never executes by itself"

        reopened.approve(approval_id)
        other = RequestContext("session-after-restart", "i-1", "gate2")
        async with asyncio.timeout(20):
            while True:
                status = (
                    await pipeline.call_tool(
                        other, "inspect_status", CanonicalPayload({"id": approval_id})
                    )
                )["structuredContent"]
                if status["status"] == "COMMITTED":
                    break
                await asyncio.sleep(0.1)
        assert (r.workspace / "summary.txt").read_text(
            encoding="utf-8"
        ) == f"Copied {PRIVATE_EMAIL}"
        assert PRIVATE_EMAIL not in json.dumps(status)
        assert r.counter.calls.count("documents.write_note") == 1


@pytest.mark.asyncio
async def test_resume_skips_approvals_whose_tool_pin_has_drifted(profile: Path) -> None:
    async with rig(profile, with_host=False) as r:
        pipeline = r.composed.pipeline
        ctx = RequestContext("session-a", "w-1", "gate2")
        await pipeline.call_tool(
            ctx, "documents.read_document", CanonicalPayload({"path": "plain.txt"})
        )
        args = CanonicalPayload({"filename": "n.txt", "content": "hello"})
        pending = await pipeline.call_tool(ctx, "documents.write_note", args)
        approval_id = pending["structuredContent"]["approval_id"]

        await pipeline.close()
        pipeline._sessions.clear()
        pipeline._listed.clear()
        pipeline._tools.clear()
        # The server's tool definition no longer matches what was approved.
        _write_pins_for(r.paths, "write_note")
        pipeline._registry = Registry(r.paths.tool_bindings, r.paths.mcp_lock)
        assert await pipeline.resume() == 0
        pipeline._approvals = InMemoryApprovals()
        pipeline._approvals.approve(approval_id)  # even an approval cannot revive it
        await asyncio.sleep(0.3)
        assert not (r.workspace / "n.txt").exists()
        assert r.counter.calls == ["documents.read_document"]


def _write_pins_for(paths: RuntimePaths, tool: str) -> None:
    stale = {"structural_hash": "0" * 64, "description_hash": "1" * 64, "pin_version": 1}
    paths.mcp_lock.write_text(json.dumps({"pins": {"documents": {tool: stale}}}), encoding="utf-8")
