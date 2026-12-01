"""Reusable async stdio MCP client driver for deterministic test scenarios.

This harness provides a foundation for all subsequent integration gates by:
- Driving MCP servers over stdio with 100% valid JSON-RPC
- Supporting duplicate req_id retry injection
- Validating stdout framing (every byte must be valid JSON-RPC)
- Providing structured error-code assertions

Example:
    async with ScriptedHost("python", "server.py", workspace) as host:
        await host.initialize()
        tools = await host.list_tools()
        result = await host.call_tool("read_document", {"path": "test.txt"})
"""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from typing import Any
from uuid import uuid4

from cloakroom.ports.types import RequestId

# A request gets 5 s. The first one (initialize) also waits for a freshly spawned server to
# import its stack, which can exceed 5 s on a loaded machine, so it gets a start-up allowance.
REQUEST_TIMEOUT = 5.0
STARTUP_TIMEOUT = 30.0


class ScriptedHost:
    """Async stdio MCP client for deterministic test scenarios."""

    def __init__(self, command: str, *args: str, cwd: str | None = None) -> None:
        """Initialize scripted host.

        Args:
            command: Command to execute (e.g., "python")
            *args: Arguments to command (e.g., "server.py", workspace_path)
            cwd: Working directory for the command
        """
        self.command = command
        self.args = args
        self.cwd = cwd
        self.process: asyncio.subprocess.Process | None = None
        self.session_id: str = uuid4().hex
        self._req_counter = 0

    async def __aenter__(self) -> ScriptedHost:
        """Start the MCP server process."""
        self.process = await asyncio.create_subprocess_exec(
            self.command,
            *self.args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            cwd=self.cwd,
        )
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Terminate the MCP server process."""
        process, self.process = self.process, None
        if process is not None and process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5.0)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                await asyncio.wait_for(process.wait(), timeout=5.0)

    def _next_req_id(self) -> str:
        """Generate next request ID."""
        self._req_counter += 1
        return f"{self.session_id}-{self._req_counter}"

    async def _send_request(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        req_id: RequestId | None = None,
        timeout: float = REQUEST_TIMEOUT,
    ) -> dict[str, Any]:
        """Send JSON-RPC request and await response.

        Args:
            method: JSON-RPC method name
            params: Optional method parameters
            req_id: Optional explicit request ID (for retry injection)

        Returns:
            JSON-RPC response dictionary

        Raises:
            RuntimeError: If process not started or communication fails
        """
        if not self.process or not self.process.stdin or not self.process.stdout:
            raise RuntimeError("Process not started")

        # Build request
        request_id = self._next_req_id() if req_id is None else req_id
        request: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            request["params"] = params

        # Send request (newline-delimited JSON)
        try:
            request_bytes = (json.dumps(request, allow_nan=False) + "\n").encode("utf-8")
            self.process.stdin.write(request_bytes)
            await asyncio.wait_for(self.process.stdin.drain(), timeout=5.0)
            response_line = await asyncio.wait_for(self.process.stdout.readline(), timeout=timeout)
        except TimeoutError:
            raise RuntimeError("Server response timeout") from None

        if not response_line:
            raise RuntimeError("No response from server")
        if not response_line.endswith(b"\n"):
            raise RuntimeError("Incomplete JSON-RPC frame")
        try:
            response = json.loads(response_line, parse_constant=_reject_constant)
        except (UnicodeError, ValueError):
            raise RuntimeError("Invalid JSON-RPC response") from None
        if type(response) is not dict or response.get("jsonrpc") != "2.0":
            raise RuntimeError("Invalid JSON-RPC version in response")
        response_id = response.get("id")
        if type(response_id) is not type(request_id) or response_id != request_id:
            raise RuntimeError("Response ID mismatch")
        if ("result" in response) == ("error" in response):
            raise RuntimeError("Invalid JSON-RPC response shape")

        return response

    async def initialize(
        self,
        protocol_version: str = "2024-11-05",
        client_info: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Initialize MCP session.

        Args:
            protocol_version: MCP protocol version
            client_info: Optional client information

        Returns:
            Server initialization response
        """
        # Build initialization params (clientInfo is required in MCP 2.x)
        if client_info is None:
            client_info = {"name": "scripted_host", "version": "1.0"}

        params: dict[str, Any] = {
            "protocolVersion": protocol_version,
            "capabilities": {},
            "clientInfo": client_info,
        }

        response = await self._send_request("initialize", params, timeout=STARTUP_TIMEOUT)

        if "error" in response:
            raise RuntimeError("Initialize failed")

        if self.process is None or self.process.stdin is None:
            raise RuntimeError("Process not started")
        self.process.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        await asyncio.wait_for(self.process.stdin.drain(), timeout=5.0)
        return _result_object(response)

    async def list_tools(self) -> list[dict[str, Any]]:
        """List available tools.

        Returns:
            List of tool definitions
        """
        response = await self._send_request("tools/list")

        if "error" in response:
            raise RuntimeError("tools/list failed")

        tools = _result_object(response).get("tools")
        if type(tools) is not list or any(type(tool) is not dict for tool in tools):
            raise RuntimeError("Invalid tools/list result")
        return tools

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None, req_id: RequestId | None = None
    ) -> dict[str, Any]:
        """Call a tool.

        Args:
            name: Tool name
            arguments: Tool arguments
            req_id: Optional explicit request ID (for retry injection)

        Returns:
            Tool call result
        """
        params: dict[str, Any] = {"name": name}
        if arguments:
            params["arguments"] = arguments

        response = await self._send_request("tools/call", params, req_id=req_id)

        if "error" in response:
            return {"error": response["error"]}

        return _result_object(response)

    async def read_resource(self, uri: str) -> dict[str, Any]:
        """Read a resource by URI.

        Args:
            uri: Resource URI

        Returns:
            Resource contents
        """
        response = await self._send_request("resources/read", {"uri": uri})

        if "error" in response:
            raise RuntimeError("resources/read failed")

        return _result_object(response)

    async def inject_duplicate_retry(
        self, name: str, arguments: dict[str, Any], original_req_id: RequestId
    ) -> dict[str, Any]:
        """Inject a duplicate request with same req_id (for retry testing).

        Args:
            name: Tool name
            arguments: Tool arguments
            original_req_id: Original request ID to reuse

        Returns:
            Tool call result
        """
        return await self.call_tool(name, arguments, req_id=original_req_id)

    def assert_error_code(self, result: dict[str, Any], expected_code: str) -> None:
        """Assert that result contains expected error code.

        Args:
            result: Tool call result
            expected_code: Expected error code

        Raises:
            AssertionError: If error code doesn't match
        """
        if "error" not in result:
            raise AssertionError(f"Expected error, got: {result}")

        error = result["error"]
        actual_code = error.get("code") if isinstance(error, dict) else str(error)

        if str(expected_code) != str(actual_code):
            raise AssertionError(f"Expected error code '{expected_code}', got: {actual_code}")

    def assert_success(self, result: dict[str, Any]) -> None:
        """Assert that result is successful (no error).

        Args:
            result: Tool call result

        Raises:
            AssertionError: If result contains error
        """
        if "error" in result or result.get("isError") is True:
            raise AssertionError("Expected a successful tool result")


def _result_object(response: dict[str, Any]) -> dict[str, Any]:
    result = response.get("result")
    if type(result) is not dict:
        raise RuntimeError("Invalid JSON-RPC result")
    return result


def _reject_constant(_value: str) -> None:
    raise ValueError("Invalid JSON number")
