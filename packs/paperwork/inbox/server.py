"""Local inbox MCP server over a directory of ``.eml`` files (read-only, untrusted content).

Tools (all R0):
- list_messages: id, sender, subject, and date of each message, optionally filtered
- read_message: headers and plain-text body of one message
- search_messages: messages whose subject or body contains a phrase

Message text is written by third parties, so everything this server returns is untrusted
input to the assistant. The server only reads; it never sends, deletes, or follows links.
"""

from __future__ import annotations

import json
import re
import sys
from email import message_from_bytes, policy
from email.message import EmailMessage
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

MAX_BYTES = 256 * 1024
MAX_BODY_CHARS = 20_000
MAX_RESULTS = 200

_MESSAGE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def _parse(path: Path) -> EmailMessage:
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ToolError("Message is too large")
        message = message_from_bytes(path.read_bytes(), policy=policy.default)
    except (OSError, ValueError):
        raise ToolError("Failed to read message") from None
    assert isinstance(message, EmailMessage)
    return message


def _body(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("plain",))
    if part is None:
        return "(no plain-text body)"
    try:
        text = part.get_content()
    except (LookupError, ValueError):
        return "(unreadable body)"
    return str(text)[:MAX_BODY_CHARS]


def create_inbox_server(mail_dir: str) -> MCPServer:
    """Create an inbox server over ``mail_dir``; every ``*.eml`` file is one message."""
    root = Path(mail_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    server = MCPServer("inbox")

    def message_path(message_id: str) -> Path:
        if type(message_id) is not str or _MESSAGE_ID.fullmatch(message_id) is None:
            raise ToolError("Invalid message id")
        path = (root / f"{message_id}.eml").resolve()
        if path.parent != root or not path.is_file():
            raise ToolError("Message not found")
        return path

    def summaries(needle: str = "", *, in_body: bool = False) -> list[dict[str, str]]:
        found: list[dict[str, str]] = []
        for path in sorted(root.glob("*.eml")):
            if path.is_symlink() or not _MESSAGE_ID.fullmatch(path.stem):
                continue
            message = _parse(path)
            subject = str(message.get("subject", ""))
            sender = str(message.get("from", ""))
            haystack = f"{subject}\n{sender}" + (f"\n{_body(message)}" if in_body else "")
            if needle and needle.lower() not in haystack.lower():
                continue
            found.append(
                {
                    "id": path.stem,
                    "from": sender,
                    "subject": subject,
                    "date": str(message.get("date", "")),
                }
            )
            if len(found) >= MAX_RESULTS:
                break
        return found

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def list_messages(query: str = "") -> str:
        """List inbox messages, optionally filtered by sender or subject (R0: read-only)."""
        return json.dumps(summaries(query), indent=2)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def search_messages(query: str) -> str:
        """Find messages whose sender, subject, or body contains a phrase (R0: read-only)."""
        if type(query) is not str or not query.strip() or len(query) > 200:
            raise ToolError("Query must be 1 to 200 characters")
        return json.dumps(summaries(query.strip(), in_body=True), indent=2)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def read_message(message_id: str) -> str:
        """Read one message: headers and plain-text body (R0: read-only, untrusted text)."""
        message = _parse(message_path(message_id))
        headers = "\n".join(
            f"{name}: {message.get(name, '')}" for name in ("From", "To", "Subject", "Date")
        )
        return f"{headers}\n\n{_body(message)}"

    return server


def main() -> None:
    """Run over stdio: ``server.py <mail_dir>``."""
    if len(sys.argv) < 2:
        print("Usage: python server.py <mail_dir>", file=sys.stderr)
        sys.exit(1)
    create_inbox_server(sys.argv[1]).run(transport="stdio")


if __name__ == "__main__":
    main()
