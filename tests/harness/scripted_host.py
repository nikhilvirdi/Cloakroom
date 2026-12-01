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
from typing import Any
from uuid import uuid4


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
            stderr=asyncio.subprocess.PIPE,
            cwd=self.cwd,
        )
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        """Terminate the MCP server process."""
        if self.process:
            self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(), timeout=5.0)
            except TimeoutError:
                self.process.kill()
                await self.process.wait()

    def _next_req_id(self) -> str:
        """Generate next request ID."""
        self._req_counter += 1
        return f"{self.session_id}-{self._req_counter}"

    async def _send_request(
        self, method: str, params: dict[str, Any] | None = None, req_id: str | None = None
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
        request_id = req_id or self._next_req_id()
        request = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
        }
        if params is not None:
            request["params"] = params

        # Send request (newline-delimited JSON)
        request_bytes = (json.dumps(request) + "\n").encode("utf-8")
        self.process.stdin.write(request_bytes)
        await self.process.stdin.drain()

        # Read response (newline-delimited JSON) with timeout
        try:
            response_line = await asyncio.wait_for(self.process.stdout.readline(), timeout=5.0)
        except TimeoutError as timeout_err:
            # Try to read stderr for debugging
            if self.process.stderr:
                stderr_data = await self.process.stderr.read()
                if stderr_data:
                    raise RuntimeError(
                        f"Server timeout. stderr: {stderr_data.decode('utf-8', errors='replace')}"
                    ) from timeout_err
            raise RuntimeError("Server response timeout") from timeout_err

        if not response_line:
            # Try to read stderr for debugging
            if self.process.stderr:
                stderr_data = await self.process.stderr.read()
                if stderr_data:
                    raise RuntimeError(
                        f"No response from server. stderr: {stderr_data.decode('utf-8', errors='replace')}"
                    )
            raise RuntimeError("No response from server")

        # Validate JSON-RPC framing
        try:
            response = json.loads(response_line)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"Invalid JSON-RPC response: {e}") from e

        # Validate response structure
        if "jsonrpc" not in response or response["jsonrpc"] != "2.0":
            raise RuntimeError("Invalid JSON-RPC version in response")

        if "id" not in response or response["id"] != request_id:
            raise RuntimeError("Response ID mismatch")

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

        response = await self._send_request("initialize", params)

        if "error" in response:
            raise RuntimeError(f"Initialize failed: {response['error']}")

        return response.get("result", {})

    async def list_tools(self) -> list[dict[str, Any]]:
        """List available tools.

        Returns:
            List of tool definitions
        """
        response = await self._send_request("tools/list")

        if "error" in response:
            raise RuntimeError(f"tools/list failed: {response['error']}")

        result = response.get("result", {})
        return result.get("tools", [])

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None = None, req_id: str | None = None
    ) -> dict[str, Any]:
        """Call a tool.

        Args:
            name: Tool name
            arguments: Tool arguments
            req_id: Optional explicit request ID (for retry injection)

        Returns:
            Tool call result
        """
        params = {"name": name}
        if arguments:
            params["arguments"] = arguments

        response = await self._send_request("tools/call", params, req_id=req_id)

        if "error" in response:
            return {"error": response["error"]}

        return response.get("result", {})

    async def read_resource(self, uri: str) -> dict[str, Any]:
        """Read a resource by URI.

        Args:
            uri: Resource URI

        Returns:
            Resource contents
        """
        response = await self._send_request("resources/read", {"uri": uri})

        if "error" in response:
            raise RuntimeError(f"resources/read failed: {response['error']}")

        return response.get("result", {})

    async def inject_duplicate_retry(
        self, name: str, arguments: dict[str, Any], original_req_id: str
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

        if expected_code not in str(actual_code):
            raise AssertionError(f"Expected error code '{expected_code}', got: {actual_code}")

    def assert_success(self, result: dict[str, Any]) -> None:
        """Assert that result is successful (no error).

        Args:
            result: Tool call result

        Raises:
            AssertionError: If result contains error
        """
        if "error" in result:
            raise AssertionError(f"Expected success, got error: {result['error']}")
