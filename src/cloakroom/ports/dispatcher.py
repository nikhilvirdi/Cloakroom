"""Dispatcher port protocol for downstream MCP server communication."""

from __future__ import annotations

from typing import Any, Protocol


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
        self, server_id: str, tool_name: str, hydrated_args: dict[str, Any], timeout_s: float
    ) -> dict[str, Any]:
        """Execute tool call on downstream MCP server.

        Args:
            server_id: MCP server identifier
            tool_name: Tool name to invoke
            hydrated_args: Hydrated arguments (original values)
            timeout_s: Execution timeout in seconds

        Returns:
            Tool result dictionary

        Raises:
            DispatcherError: If execution fails or times out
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
