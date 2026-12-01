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
