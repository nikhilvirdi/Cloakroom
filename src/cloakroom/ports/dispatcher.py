"""Dispatcher port protocol for downstream MCP server communication."""

from __future__ import annotations

from typing import Any, Protocol

from cloakroom.ports.execution import DispatchAuthorization
from cloakroom.ports.payload import CanonicalPayload


class DispatcherPort(Protocol):
    """Port for downstream MCP client pool and tool execution."""

    async def list_tools(self, server_id: str) -> list[dict[str, Any]]:
        """List available tools from downstream MCP server.

        Args:
            server_id: MCP server identifier

        Returns:
            List of tool definitions with name, description, and input schema

        Raises:
            DispatcherError: If server communication fails
        """
        ...

    async def call_tool(
        self,
        authorization: DispatchAuthorization,
        hydrated_args: CanonicalPayload,
        timeout_s: float,
    ) -> dict[str, Any]:
        """Execute once at the server and tool pinned in the authorization.

        Consume the authorization with arguments_for_handoff immediately before
        sending. Frame those exact argument bytes without float conversion or
        a JSON decode/re-encode. Never retry an ambiguous mutating dispatch.
        """
        ...

    async def read_resource(self, server_id: str, uri: str, timeout_s: float) -> dict[str, Any]:
        """Read resource from downstream MCP server.

        Args:
            server_id: MCP server identifier
            uri: Resource URI
            timeout_s: Read timeout in seconds

        Returns:
            Resource content dictionary

        Raises:
            DispatcherError: If resource read fails or times out
        """
        ...

    async def shutdown(self) -> None:
        """Shutdown all downstream connections gracefully."""
        ...
