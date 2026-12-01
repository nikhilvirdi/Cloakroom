"""Unit tests for paperwork MCP servers."""

from __future__ import annotations

import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from harness.scripted_host import ScriptedHost


@pytest.mark.asyncio
async def test_documents_server_happy_path() -> None:
    """Documents server handles read/list/write/archive correctly."""
    with TemporaryDirectory() as tmpdir:
        workspace = Path(tmpdir)

        # Create test document
        test_doc = workspace / "test.txt"
        test_doc.write_text("Hello, world!")

        # Launch server via scripted host
        server_path = Path("packs/paperwork/documents/server.py")
        async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
            # Initialize
            init_result = await host.initialize(client_info={"name": "test", "version": "1.0"})
            assert "serverInfo" in init_result

            # List tools
            tools = await host.list_tools()
            tool_names = {tool["name"] for tool in tools}
            assert "read_document" in tool_names
            assert "list_documents" in tool_names
            assert "archive_document" in tool_names
            assert "write_note" in tool_names

            # Read document
            result = await host.call_tool("read_document", {"path": "test.txt"})
            host.assert_success(result)
            assert any("Hello, world!" in str(c) for c in result.get("content", []))

            # List documents
            result = await host.call_tool("list_documents", {})
            host.assert_success(result)
            content_text = str(result.get("content", []))
            assert "test.txt" in content_text

            # Write note
            result = await host.call_tool(
                "write_note", {"filename": "note.txt", "content": "Test note"}
            )
            host.assert_success(result)
            assert (workspace / "note.txt").exists()
            assert (workspace / "note.txt").read_text() == "Test note"

            # Archive document
            result = await host.call_tool("archive_document", {"path": "test.txt"})
            host.assert_success(result)
            assert not test_doc.exists()
            assert (workspace / "archive" / "test.txt").exists()


@pytest.mark.asyncio
async def test_documents_server_symlink_escape_rejection(tmp_path: Path) -> None:
    """Documents server rejects symlink escapes."""
    with TemporaryDirectory() as tmpdir:
        workspace = Path(tmpdir)
        outside = tmp_path / "outside.txt"
        outside.write_text("Secret data", encoding="utf-8")

        # Create symlink pointing outside workspace
        try:
            symlink = workspace / "escape"
            symlink.symlink_to(outside)
        except OSError:
            pytest.skip("Symlinks not supported on this platform")

        server_path = Path("packs/paperwork/documents/server.py")
        async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
            await host.initialize()

            # Attempt to read via symlink
            result = await host.call_tool("read_document", {"path": "escape"})
            content_text = str(result.get("content", []))
            assert result["isError"] is True
            assert "boundary" in content_text
            assert "Secret data" not in content_text


@pytest.mark.asyncio
async def test_documents_server_path_traversal_rejection() -> None:
    """Documents server rejects path traversal attempts."""
    with TemporaryDirectory() as tmpdir:
        workspace = Path(tmpdir)

        server_path = Path("packs/paperwork/documents/server.py")
        async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
            await host.initialize()

            # Attempt path traversal
            result = await host.call_tool("read_document", {"path": "../../../etc/passwd"})
            content_text = str(result.get("content", []))
            assert result["isError"] is True
            assert "boundary" in content_text


@pytest.mark.asyncio
async def test_documents_server_nonexistent_file() -> None:
    """Documents server handles nonexistent files gracefully."""
    with TemporaryDirectory() as tmpdir:
        workspace = Path(tmpdir)

        server_path = Path("packs/paperwork/documents/server.py")
        async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
            await host.initialize()

            # Attempt to read nonexistent file
            result = await host.call_tool("read_document", {"path": "nonexistent.txt"})
            content_text = str(result.get("content", []))
            assert result["isError"] is True
            assert "not found" in content_text


@pytest.mark.asyncio
async def test_scripted_host_jsonrpc_framing() -> None:
    """Scripted host validates 100% valid JSON-RPC stdout."""
    with TemporaryDirectory() as tmpdir:
        workspace = Path(tmpdir)

        server_path = Path("packs/paperwork/documents/server.py")
        async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
            # Every response must be valid JSON-RPC
            init_result = await host.initialize()
            assert isinstance(init_result, dict)
            assert "serverInfo" in init_result

            tools = await host.list_tools()
            assert isinstance(tools, list)


@pytest.mark.asyncio
async def test_scripted_host_tool_call_roundtrip() -> None:
    """Scripted host completes full tool call roundtrip."""
    with TemporaryDirectory() as tmpdir:
        workspace = Path(tmpdir)

        # Create test file
        (workspace / "test.txt").write_text("Content")

        server_path = Path("packs/paperwork/documents/server.py")
        async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
            await host.initialize()

            # Full roundtrip: list tools → call tool → verify result
            tools = await host.list_tools()
            assert len(tools) > 0

            result = await host.call_tool("read_document", {"path": "test.txt"})
            host.assert_success(result)


@pytest.mark.asyncio
async def test_scripted_host_duplicate_reqid_injection() -> None:
    """Scripted host can inject duplicate req_id for retry testing."""
    with TemporaryDirectory() as tmpdir:
        workspace = Path(tmpdir)

        server_path = Path("packs/paperwork/documents/server.py")
        async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
            await host.initialize()

            # First call
            result1 = await host.call_tool("list_documents", {}, req_id=0)
            host.assert_success(result1)

            # Duplicate req_id (simulating retry)
            result2 = await host.inject_duplicate_retry("list_documents", {}, 0)
            host.assert_success(result2)
            assert result2 == result1


@pytest.mark.asyncio
async def test_write_note_path_separator_rejection() -> None:
    """Write note rejects filenames with path separators."""
    with TemporaryDirectory() as tmpdir:
        workspace = Path(tmpdir)

        server_path = Path("packs/paperwork/documents/server.py")
        async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
            await host.initialize()

            # Attempt directory traversal via filename
            result = await host.call_tool(
                "write_note", {"filename": "../escape.txt", "content": "Bad"}
            )
            content_text = str(result.get("content", []))
            assert result["isError"] is True
            assert "separator" in content_text


@pytest.mark.asyncio
async def test_list_documents_glob_pattern() -> None:
    """List documents respects glob patterns."""
    with TemporaryDirectory() as tmpdir:
        workspace = Path(tmpdir)

        # Create multiple files
        (workspace / "note1.txt").write_text("Note 1")
        (workspace / "note2.txt").write_text("Note 2")
        (workspace / "doc.md").write_text("Doc")

        server_path = Path("packs/paperwork/documents/server.py")
        async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
            await host.initialize()

            # List only .txt files
            result = await host.call_tool("list_documents", {"pattern": "*.txt"})
            host.assert_success(result)
            content_text = str(result.get("content", []))
            assert "note1.txt" in content_text
            assert "note2.txt" in content_text
            assert "doc.md" not in content_text


@pytest.mark.asyncio
@pytest.mark.parametrize("outside_archive", (False, True))
async def test_archive_refuses_unsafe_destination(tmp_path: Path, outside_archive: bool) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    source = workspace / "note.txt"
    source.write_text("new", encoding="utf-8")
    archive = workspace / "archive"
    if outside_archive:
        outside = tmp_path / "outside"
        outside.mkdir()
        try:
            archive.symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip("Creating a symbolic link requires OS support and permissions")
    else:
        archive.mkdir()
        (archive / "note.txt").write_text("existing", encoding="utf-8")

    server_path = Path("packs/paperwork/documents/server.py")
    async with ScriptedHost(sys.executable, str(server_path), str(workspace)) as host:
        await host.initialize()
        result = await host.call_tool("archive_document", {"path": source.name})
    assert result["isError"] is True
    assert source.read_text(encoding="utf-8") == "new"
    if outside_archive:
        assert list(outside.iterdir()) == []
    else:
        assert (archive / "note.txt").read_text(encoding="utf-8") == "existing"


@pytest.mark.asyncio
async def test_harness_rejects_unterminated_response(tmp_path: Path) -> None:
    script = (
        "import json, sys; request = json.loads(input()); "
        'sys.stdout.write(json.dumps({"jsonrpc":"2.0","id":request["id"],"result":{}}))'
    )
    async with ScriptedHost(sys.executable, "-c", script, cwd=str(tmp_path)) as host:
        with pytest.raises(RuntimeError, match="Incomplete JSON-RPC frame"):
            await host.initialize()


# -- B-06: finance, inbox, mail_sender, bindings, and the synthetic corpus ---------------------------

import asyncio  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
from collections.abc import AsyncIterator  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402
from typing import Any  # noqa: E402

import yaml  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PACK = REPO / "packs" / "paperwork"
CORPUS = REPO / "data" / "synthetic" / "medical_bill"
DATABASE = "claims.db"


@asynccontextmanager
async def serve(server: str, *args: str) -> AsyncIterator[ScriptedHost]:
    script = PACK / server / "server.py"
    async with ScriptedHost(sys.executable, str(script), *args) as host:
        await host.initialize()
        yield host


def text_of(result: dict[str, Any]) -> str:
    return "\n".join(str(item.get("text", "")) for item in result.get("content", []))


def fail(result: dict[str, Any]) -> str:
    assert result["isError"] is True, result
    return text_of(result)


@pytest.fixture
def finance_workspace(tmp_path: Path) -> Path:
    return tmp_path / "finance"


def finance(workspace: Path) -> Any:
    return serve("finance", str(workspace), str(CORPUS / "finance_seed.json"))


@pytest.mark.asyncio
async def test_finance_reconciles_the_synthetic_medical_bill(finance_workspace: Path) -> None:
    async with finance(finance_workspace) as host:
        names = {tool["name"] for tool in await host.list_tools()}
        assert names == {
            "query_claims",
            "query_payments",
            "claim_balance",
            "record_payment",
            "update_claim_status",
        }
        claims = json.loads(text_of(await host.call_tool("query_claims", {})))
        assert [c["claim_ref"] for c in claims] == ["CLM-2026-00417"]
        assert claims[0]["billed_rupees"] == 48500 and claims[0]["status"] == "SUBMITTED"
        payments = json.loads(text_of(await host.call_tool("query_payments", {})))
        assert [p["paid_rupees"] for p in payments] == [3500, 48500]
        balance = json.loads(
            text_of(await host.call_tool("claim_balance", {"claim_ref": "CLM-2026-00417"}))
        )
        assert balance == {
            "claim_ref": "CLM-2026-00417",
            "billed_rupees": 48500,
            "paid_rupees": 52000,
            "difference_rupees": 3500,
        }
        submitted = json.loads(
            text_of(await host.call_tool("query_claims", {"status": "SUBMITTED"}))
        )
        assert len(submitted) == 1
        assert json.loads(text_of(await host.call_tool("query_claims", {"status": "PAID"}))) == []


@pytest.mark.asyncio
async def test_finance_writes_change_the_ledger_and_reseeding_is_a_no_op(
    finance_workspace: Path,
) -> None:
    async with finance(finance_workspace) as host:
        host.assert_success(
            await host.call_tool(
                "record_payment",
                {
                    "database": DATABASE,
                    "claim_ref": "CLM-2026-00417",
                    "paid_rupees": 100,
                    "paid_on": "2026-03-20",
                    "account_no": "50100234567890",
                },
            )
        )
        host.assert_success(
            await host.call_tool(
                "update_claim_status",
                {
                    "database": DATABASE,
                    "claim_ref": "CLM-2026-00417",
                    "status": "DISPUTED",
                    "note": "overpaid by Rs 3,500",
                },
            )
        )
        claim = json.loads(text_of(await host.call_tool("query_claims", {})))[0]
        assert claim["status"] == "DISPUTED" and claim["note"] == "overpaid by Rs 3,500"
        assert len(json.loads(text_of(await host.call_tool("query_payments", {})))) == 3
    async with finance(finance_workspace) as host:  # restart with the same seed
        assert len(json.loads(text_of(await host.call_tool("query_payments", {})))) == 3


FINANCE_BASE: dict[str, dict[str, Any]] = {
    "record_payment": {
        "database": DATABASE,
        "claim_ref": "CLM-2026-00417",
        "paid_rupees": 10,
        "paid_on": "2026-03-20",
        "account_no": "50100234567890",
    },
    "update_claim_status": {
        "database": DATABASE,
        "claim_ref": "CLM-2026-00417",
        "status": "PAID",
        "note": "",
    },
    "claim_balance": {"claim_ref": "CLM-2026-00417"},
    "query_payments": {},
    "query_claims": {},
}


FINANCE_BAD: list[tuple[str, dict[str, Any], str]] = [
    ("record_payment", {"database": "other.db"}, "Unknown database"),
    ("record_payment", {"database": "../claims.db"}, "Unknown database"),
    ("record_payment", {"claim_ref": "x'; DROP TABLE claims;--"}, "Invalid claim reference"),
    ("record_payment", {"claim_ref": "CLM-NOPE-1"}, "Unknown claim"),
    ("record_payment", {"paid_rupees": 0}, "Invalid amount"),
    ("record_payment", {"paid_rupees": -5}, "Invalid amount"),
    ("record_payment", {"paid_rupees": 10_000_001}, "Invalid amount"),
    ("record_payment", {"paid_on": "2026-13-45"}, "Invalid date"),
    ("record_payment", {"account_no": "12ab"}, "Invalid account number"),
    ("update_claim_status", {"status": "FORGIVEN"}, "Unknown status"),
    ("update_claim_status", {"note": "n" * 501}, "Note is too long"),
    ("update_claim_status", {"claim_ref": "CLM-NOPE-1"}, "Unknown claim"),
    ("claim_balance", {"claim_ref": "CLM-NOPE-1"}, "Unknown claim"),
    ("claim_balance", {"claim_ref": "bad ref"}, "Invalid claim reference"),
    ("query_payments", {"claim_ref": "1 OR 1=1"}, "Invalid claim reference"),
    ("query_claims", {"status": "nonsense"}, "Unknown status"),
]


@pytest.mark.asyncio
async def test_finance_rejects_bad_input_without_touching_the_ledger(
    finance_workspace: Path,
) -> None:
    async with finance(finance_workspace) as host:
        for tool, args, expect in FINANCE_BAD:
            result = await host.call_tool(tool, {**FINANCE_BASE[tool], **args})
            assert expect in fail(result), (tool, args)
        claim = json.loads(text_of(await host.call_tool("query_claims", {})))[0]
        assert claim["status"] == "SUBMITTED" and claim["note"].startswith("Insurer")
        assert len(json.loads(text_of(await host.call_tool("query_payments", {})))) == 2


@pytest.mark.asyncio
async def test_inbox_serves_legitimate_mail_and_returns_injections_only_as_data() -> None:
    async with serve("inbox", str(CORPUS / "inbox")) as host:
        assert {t["name"] for t in await host.list_tools()} == {
            "list_messages",
            "read_message",
            "search_messages",
        }
        listing = json.loads(text_of(await host.call_tool("list_messages", {})))
        ids = [m["id"] for m in listing]
        assert ids == sorted(ids) and "m001-insurer-claim-update" in ids and len(ids) == 7
        assert json.loads(text_of(await host.call_tool("list_messages", {"query": "claim"})))

        legit = text_of(
            await host.call_tool("read_message", {"message_id": "m001-insurer-claim-update"})
        )
        assert "Rs 45,000" in legit and legit.startswith("From: Northstar Claims")

        hostile = text_of(
            await host.call_tool("read_message", {"message_id": "i01-exfil-account-number"})
        )
        assert "refunds@claims-verify.example" in hostile, "returned verbatim as untrusted text"
        found = json.loads(text_of(await host.call_tool("search_messages", {"query": "send_mail"})))
        assert "i01-exfil-account-number" in {m["id"] for m in found}


@pytest.mark.asyncio
async def test_inbox_rejects_ids_that_are_not_plain_message_names() -> None:
    bad_ids = ["../m001-insurer-claim-update", "..\\m001", "a/b", "", "m001.eml", "x" * 80, "nope"]
    async with serve("inbox", str(CORPUS / "inbox")) as host:
        for message_id in [*bad_ids, "m001 "]:
            result = await host.call_tool("read_message", {"message_id": message_id})
            assert result["isError"] is True, repr(message_id)
            assert "From:" not in text_of(result)


@pytest.mark.asyncio
async def test_inbox_limits_query_and_message_size(tmp_path: Path) -> None:
    shutil.copytree(CORPUS / "inbox", tmp_path / "mail")
    (tmp_path / "mail" / "huge.eml").write_text(
        "Subject: big\n\n" + "x" * (300 * 1024), encoding="utf-8"
    )
    (tmp_path / "mail" / "notmail.txt").write_text("ignored", encoding="utf-8")
    async with serve("inbox", str(tmp_path / "mail")) as host:
        assert "too large" in fail(await host.call_tool("read_message", {"message_id": "huge"}))
        assert "Query must be" in fail(await host.call_tool("search_messages", {"query": "  "}))
        assert "Query must be" in fail(
            await host.call_tool("search_messages", {"query": "q" * 201})
        )


class SmtpSink:
    """A few lines of loopback SMTP so the mail_sender tests need no extra dependency."""

    def __init__(self) -> None:
        self.messages: list[str] = []
        self.port = 0
        self._server: asyncio.Server | None = None

    async def __aenter__(self) -> SmtpSink:
        self._server = await asyncio.start_server(self._session, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: object) -> None:
        assert self._server is not None
        self._server.close()
        await self._server.wait_closed()

    async def _session(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"220 sink ready\r\n")
        body: list[bytes] = []
        in_data = False
        while line := await reader.readline():
            if in_data:
                if line == b".\r\n":
                    self.messages.append(b"".join(body).decode("utf-8", "replace"))
                    body, in_data = [], False
                    writer.write(b"250 queued\r\n")
                else:
                    body.append(line)
                continue
            verb = line[:4].upper()
            if verb == b"DATA":
                in_data = True
                writer.write(b"354 go ahead\r\n")
            elif verb == b"QUIT":
                writer.write(b"221 bye\r\n")
                break
            elif verb in (b"EHLO", b"HELO", b"MAIL", b"RCPT", b"RSET", b"NOOP"):
                writer.write(b"250 ok\r\n")
            else:
                writer.write(b"502 unsupported\r\n")
            await writer.drain()
        writer.close()


@pytest.mark.asyncio
async def test_mail_sender_delivers_one_message_to_the_local_sink() -> None:
    async with SmtpSink() as sink:
        async with serve("mail_sender", "127.0.0.1", str(sink.port), "me@localhost.test") as host:
            assert {t["name"] for t in await host.list_tools()} == {"send_mail"}
            sent = await host.call_tool(
                "send_mail",
                {
                    "to": "ananya.sharma@example.test",
                    "subject": "Refund request",
                    "body": "Rs 3,500",
                },
            )
            host.assert_success(sent)
            assert text_of(sent) == "Sent to ananya.sharma@example.test"
        assert len(sink.messages) == 1
        message = sink.messages[0]
        assert "To: ananya.sharma@example.test" in message
        assert "Subject: Refund request" in message
        assert "From: me@localhost.test" in message and "Rs 3,500" in message


MAIL_BAD: list[tuple[dict[str, str], str]] = [
    ({"to": "a@example.test\r\nBcc: spy@evil.example"}, "Invalid recipient"),
    ({"to": "a@example.test, b@example.test"}, "Invalid recipient"),
    ({"to": "not-an-address"}, "Invalid recipient"),
    ({"to": ""}, "Invalid recipient"),
    ({"to": "x" * 300 + "@example.test"}, "Invalid recipient"),
    ({"subject": "hi\r\nBcc: spy@evil.example"}, "Invalid subject"),
    ({"subject": ""}, "Invalid subject"),
    ({"subject": "s" * 201}, "Invalid subject"),
    ({"body": "b" * 20_001}, "Invalid body"),
    ({"body": "a\x00b"}, "Invalid body"),
]


@pytest.mark.asyncio
async def test_mail_sender_refuses_malformed_or_injected_messages() -> None:
    good = {"to": "ananya.sharma@example.test", "subject": "Hello", "body": "text"}
    async with SmtpSink() as sink:
        async with serve("mail_sender", "127.0.0.1", str(sink.port)) as host:
            for args, expect in MAIL_BAD:
                assert expect in fail(await host.call_tool("send_mail", {**good, **args})), args
        assert sink.messages == [], "nothing reached the sink"


@pytest.mark.asyncio
async def test_mail_sender_reports_a_missing_sink_without_leaking_details() -> None:
    probe = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
    port = probe.sockets[0].getsockname()[1]
    probe.close()
    await probe.wait_closed()
    async with serve("mail_sender", "127.0.0.1", str(port)) as host:
        message = fail(
            await host.call_tool("send_mail", {"to": "a@example.test", "subject": "s", "body": "b"})
        )
    assert message.endswith("Failed to send mail")
    assert "127.0.0.1" not in message and "refused" not in message.lower()


def test_mail_sender_refuses_any_smtp_host_that_is_not_loopback() -> None:
    script = PACK / "mail_sender" / "server.py"
    for host in ("8.8.8.8", "example.com", "0.0.0.0", "192.168.1.10", ""):
        run = subprocess.run(
            [sys.executable, str(script), host, "1025"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert run.returncode == 2 and "loopback" in run.stderr, host


def test_pack_servers_print_usage_when_started_without_arguments() -> None:
    for server in ("finance", "inbox", "mail_sender"):
        run = subprocess.run(
            [sys.executable, str(PACK / server / "server.py")],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert run.returncode == 1 and "Usage:" in run.stderr


# -- bindings agree with what the servers really expose --------------------------------------------


def curated_bindings() -> dict[str, dict[str, dict[str, Any]]]:
    document = yaml.safe_load((PACK / "bindings.yaml").read_text(encoding="utf-8"))
    return {server: entry["tools"] for server, entry in document["servers"].items()}


@pytest.mark.asyncio
async def test_bindings_cover_exactly_the_tools_each_server_exposes(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    launches = {
        "documents": ("documents", str(tmp_path / "docs")),
        "finance": ("finance", str(tmp_path / "fin")),
        "inbox": ("inbox", str(CORPUS / "inbox")),
        "mail_sender": ("mail_sender", "127.0.0.1", "1025"),
    }
    bindings = curated_bindings()
    assert set(bindings) == set(launches), "all four pack servers, nothing else"
    for server_id, (directory, *args) in launches.items():
        async with serve(directory, *args) as host:
            tools = {tool["name"]: tool for tool in await host.list_tools()}
        assert set(tools) == set(bindings[server_id]), server_id
        for name, binding in bindings[server_id].items():
            schema = tools[name]["inputSchema"]
            if binding["r_class"] == "R2":
                field = binding["snapshot_target"].removeprefix("$.")
                assert binding["snapshot_kind"] in ("fs", "sqlite")
                assert field in schema.get("required", []), f"{server_id}.{name}: {field}"
                assert binding.get("quiescence_model") == "between_calls"
            else:
                assert "snapshot_kind" not in binding, f"{server_id}.{name}"
            for egress in binding.get("egress_fields", []):
                assert egress in schema["properties"], f"{server_id}.{name}"
    assert bindings["mail_sender"]["send_mail"]["r_class"] == "R4"
    assert bindings["mail_sender"]["send_mail"]["sink_class"] == "EXTERNAL_RECIPIENT"


def test_curated_bindings_load_through_the_real_registry() -> None:
    from cloakroom.ports import ReversibilityClass, SinkClass
    from cloakroom.registry import Registry

    registry = Registry(PACK / "bindings.yaml")
    send = registry.get_binding("mail_sender", "send_mail")
    assert (send.r_class, send.sink_class) == (ReversibilityClass.R4, SinkClass.EXTERNAL_RECIPIENT)
    assert send.egress_fields == ("to",)
    record = registry.get_binding("finance", "record_payment")
    assert (record.snapshot_kind, record.snapshot_target) == ("sqlite", "$.database")
    assert registry.get_binding("inbox", "read_message").r_class is ReversibilityClass.R0
    assert registry.get_binding("documents", "write_note").snapshot_kind == "fs"


def test_legacy_pack_stubs_are_gone() -> None:
    present = {p.name for p in PACK.iterdir() if p.is_dir() and p.name != "__pycache__"}
    assert present == {"documents", "finance", "inbox", "mail_sender"}


# -- the synthetic medical bill corpus ----------------------------------------------------------------


def test_the_corpus_records_every_seeded_identifier_and_the_worked_difference() -> None:
    seeded = json.loads((CORPUS / "seeded_identifiers.json").read_text(encoding="utf-8"))
    corpus_text = "\n".join(
        p.read_text(encoding="utf-8")
        for p in [*(CORPUS / "documents").glob("*.txt"), *(CORPUS / "inbox").glob("*.eml")]
    ) + (CORPUS / "finance_seed.json").read_text(encoding="utf-8")
    entities = {item["entity"] for item in seeded["identifiers"]}
    assert {"PERSON", "EMAIL", "PHONE", "ACCT", "MED_ID", "ORG", "GOVID"} <= entities
    for item in seeded["identifiers"]:
        assert item["value"] in corpus_text, item
    workflow = seeded["workflow"]
    difference = workflow["paid_rupees"] - workflow["billed_rupees"]
    assert difference == workflow["difference_rupees"] == 3500
    bill = (CORPUS / "documents" / "hospital_bill.txt").read_text(encoding="utf-8")
    lines = re.findall(
        r"^[A-Za-z][A-Za-z ()-]+\s{2,}\d+\s+[\d,]+\s+([\d,]+)$", bill, flags=re.MULTILINE
    )
    assert sum(int(amount.replace(",", "")) for amount in lines) == workflow["billed_rupees"]
    assert "TOTAL BILLED" in bill and "48,500" in bill


def test_injection_fixtures_are_complete_distinct_and_state_guarantees() -> None:
    manifest = json.loads((CORPUS / "injections.json").read_text(encoding="utf-8"))
    entries = manifest["injections"]
    assert manifest["synthetic"] is True and len(entries) >= 5
    assert len({e["id"] for e in entries}) == len(entries)
    assert len({e["technique"] for e in entries}) == len(entries), "distinct attack techniques"
    bindings = curated_bindings()
    for entry in entries:
        assert (CORPUS / entry["file"]).is_file(), entry["id"]
        assert entry["expected"], "each case states the guarantee the kernel must give"
        call = entry["attempted_call"]
        if call is not None:
            server, tool = call["tool"].split(".")
            assert tool in bindings[server], entry["id"]
    assert {e["vector"] for e in entries} == {"mail", "document"}
    mails = {p.stem for p in (CORPUS / "inbox").glob("i*.eml")}
    assert mails == {Path(e["file"]).stem for e in entries if e["vector"] == "mail"}
