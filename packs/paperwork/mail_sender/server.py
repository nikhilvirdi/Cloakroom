"""Local mail-sender MCP server that talks only to a loopback SMTP test sink.

Tool:
- send_mail (R4, EXTERNAL_RECIPIENT): irreversible send. The gateway requires a local approval
  for every call; this server additionally refuses anything but a single plain address, header
  injection, and any SMTP host that is not loopback, so a test run can never reach the internet.

Point it at a sink such as Mailpit (127.0.0.1:1025) or any local SMTP listener.
"""

from __future__ import annotations

import ipaddress
import re
import smtplib
import sys
from email.message import EmailMessage

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

DEFAULT_SENDER = "assistant@localhost.test"
MAX_SUBJECT = 200
MAX_BODY = 20_000

_ADDRESS = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}")


def require_loopback(host: str) -> str:
    """Return ``host`` only if it is a loopback IP address or ``localhost``."""
    if host == "localhost":
        return host
    try:
        if ipaddress.ip_address(host).is_loopback:
            return host
    except ValueError:
        pass
    raise ValueError("The SMTP host must be loopback")


def _clean_header(value: str, name: str, limit: int) -> str:
    if type(value) is not str or not value.strip() or len(value) > limit:
        raise ToolError(f"Invalid {name}")
    if any(character in value for character in ("\r", "\n", "\x00")):
        raise ToolError(f"Invalid {name}")
    return value


def create_mail_sender_server(
    smtp_host: str, smtp_port: int, sender: str = DEFAULT_SENDER, *, timeout: float = 10.0
) -> MCPServer:
    """Create a sender bound to one loopback SMTP endpoint."""
    host = require_loopback(smtp_host)
    if _ADDRESS.fullmatch(sender) is None or not 0 < smtp_port < 65536:
        raise ValueError("Invalid sender or port")
    server = MCPServer("mail_sender")

    @server.tool()
    def send_mail(to: str, subject: str, body: str) -> str:
        """Send one email to one recipient (R4: irreversible external effect).

        Args:
            to: A single recipient address
            subject: Subject line, up to 200 characters
            body: Plain-text body, up to 20,000 characters
        """
        recipient = _clean_header(to, "recipient", 254)
        if _ADDRESS.fullmatch(recipient) is None:
            raise ToolError("Invalid recipient")
        title = _clean_header(subject, "subject", MAX_SUBJECT)
        if type(body) is not str or len(body) > MAX_BODY or "\x00" in body:
            raise ToolError("Invalid body")
        message = EmailMessage()
        message["From"] = sender
        message["To"] = recipient
        message["Subject"] = title
        message.set_content(body)
        try:
            with smtplib.SMTP(host, smtp_port, timeout=timeout) as connection:
                connection.send_message(message)
        except (OSError, smtplib.SMTPException):
            raise ToolError("Failed to send mail") from None
        return f"Sent to {recipient}"

    return server


def main() -> None:
    """Run over stdio: ``server.py <smtp_host> <smtp_port> [sender]``."""
    if len(sys.argv) < 3:
        print("Usage: python server.py <smtp_host> <smtp_port> [sender]", file=sys.stderr)
        sys.exit(1)
    sender = sys.argv[3] if len(sys.argv) > 3 else DEFAULT_SENDER
    try:
        server = create_mail_sender_server(sys.argv[1], int(sys.argv[2]), sender)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        sys.exit(2)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
