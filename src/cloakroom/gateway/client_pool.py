"""Downstream MCP client pool implementing DispatcherPort over stdio child processes."""

from __future__ import annotations

import asyncio
import json
import math
import os
from collections.abc import Callable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.errors import DispatcherError, ErrorCode
from cloakroom.gateway._credentials import keychain_lookup
from cloakroom.gateway._frames import (
    MAX_FRAME_BYTES,
    FrameError,
    Message,
    decode_downstream_frame,
    encode,
)
from cloakroom.gateway.confinement import ConfinementError, ConfinementPolicy, confine
from cloakroom.gateway.protocol import (
    BLOCKED_METHODS,
    METHOD_NOT_FOUND,
    SUPPORTED_PROTOCOL_VERSIONS,
    capability_blocked_frame,
    error_frame,
    sanitize_progress,
)
from cloakroom.ports.execution import DispatchAuthorization
from cloakroom.ports.payload import CanonicalPayload

_ENV_ALLOWLIST = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "LANG",
        "LC_ALL",
        "VIRTUAL_ENV",
        "PYTHONPATH",
        "PYTHONUTF8",
        "PYTHONIOENCODING",
    }
)
_MAX_PAGES = 100
_SHUTDOWN_GRACE_SECONDS = 2.0

ProgressCallback = Callable[[str, dict[str, Any]], None]
ToolsChangedCallback = Callable[[str], None]
CredentialLookup = Callable[[str, str], str | None]


class UncertainOutcomeError(DispatcherError):
    """A mutating call may or may not have taken effect. It is never retried."""

    code = ErrorCode.UNCERTAIN_OUTCOME
    message = "Downstream outcome is uncertain."


class DownstreamError(DispatcherError):
    """The server answered with a JSON-RPC error. ``payload`` is raw and must be cloaked."""

    code = ErrorCode.CLOAKED_ERROR
    message = "Downstream returned an error."

    def __init__(self, payload: Mapping[str, Any]) -> None:
        super().__init__()
        self.payload = dict(payload)


@dataclass(frozen=True, slots=True, repr=False)
class ServerSpec:
    """How to launch one downstream server."""

    command: str
    args: tuple[str, ...] = ()
    cwd: str | None = None
    env: Mapping[str, str] = field(default_factory=dict)
    credentials: tuple[str, ...] = ()  # env var names resolved lazily from the keychain
    # Opt-in OS confinement. ``None`` or mode ``off`` launches the server as before; mode
    # ``required`` wraps it in macOS sandbox-exec or Linux bubblewrap, or refuses to start it.
    confinement: ConfinementPolicy | None = None


@dataclass(slots=True)
class _Pending:
    future: asyncio.Future[Mapping[str, Any]]
    mutating: bool


@dataclass(eq=False)
class _Connection:
    server_id: str
    process: asyncio.subprocess.Process
    pending: dict[int, _Pending] = field(default_factory=dict)
    write_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_id: int = 0
    dead: bool = False
    reader: asyncio.Task[None] | None = None
    tasks: set[asyncio.Task[None]] = field(default_factory=set)

    def new_id(self) -> int:
        self.next_id += 1
        return self.next_id


class ClientPool:
    """Lazily spawn, multiplex, and tear down downstream servers. No call is ever retried."""

    def __init__(
        self,
        servers: Mapping[str, ServerSpec],
        *,
        credentials: CredentialLookup = keychain_lookup,
        startup_timeout: float = 15.0,
        request_timeout: float = 30.0,
        on_progress: ProgressCallback | None = None,
        on_tools_changed: ToolsChangedCallback | None = None,
        base_env: Mapping[str, str] | None = None,
        protected_paths: Sequence[str] | None = None,
    ) -> None:
        self._servers = dict(servers)
        # What a confined server must never reach. Defaults to the profile directory (~/.cloak).
        self._protected = (
            [str(RuntimePaths().root)] if protected_paths is None else list(protected_paths)
        )
        self._credentials = credentials
        self._startup_timeout = startup_timeout
        self._request_timeout = request_timeout
        self._on_progress = on_progress
        self._on_tools_changed = on_tools_changed
        self._base_env = os.environ if base_env is None else base_env
        self._connections: dict[str, _Connection] = {}
        self._spawn_locks: dict[str, asyncio.Lock] = {}
        self._closed = False

    # -- DispatcherPort -----------------------------------------------------------------------

    async def list_tools(self, server_id: str) -> list[dict[str, Any]]:
        conn = await self._connection(server_id)
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            params = {} if cursor is None else {"cursor": cursor}
            result = await self._request(conn, "tools/list", params, self._request_timeout)
            page = result.get("tools")
            if type(page) is not list or any(
                type(tool) is not dict or type(tool.get("name")) is not str for tool in page
            ):
                raise DispatcherError() from None
            tools.extend(page)
            cursor = result.get("nextCursor")
            if cursor is None:
                return tools
            if type(cursor) is not str:
                raise DispatcherError() from None
        raise DispatcherError() from None

    async def call_tool(
        self,
        authorization: DispatchAuthorization,
        hydrated_args: CanonicalPayload,
        timeout_s: float,
    ) -> dict[str, Any]:
        """Send the authorized bytes once; a lost or late reply is UNCERTAIN, never retried."""
        if (
            type(authorization) is not DispatchAuthorization
            or type(hydrated_args) is not CanonicalPayload
            or not _valid_timeout(timeout_s)
        ):
            raise DispatcherError() from None
        request = authorization.request.call.request
        authorization.verify_payload(hydrated_args)
        if b"\n" in hydrated_args.as_bytes() or b"\r" in hydrated_args.as_bytes():
            raise DispatcherError() from None
        # Everything that can fail without side effects happens before the handoff is consumed.
        conn = await self._connection(request.server_id)
        body = authorization.arguments_for_handoff(hydrated_args)
        request_id = conn.new_id()
        frame = (
            b'{"jsonrpc":"2.0","id":%d,"method":"tools/call","params":{"name":%s,"arguments":%s}}\n'
            % (
                request_id,
                json.dumps(request.tool_name).encode("ascii"),
                body,
            )
        )
        reply = await self._roundtrip(conn, request_id, frame, timeout_s, mutating=True)
        return _result(reply, mutating=True)

    async def read_resource(self, server_id: str, uri: str, timeout_s: float) -> dict[str, Any]:
        if type(uri) is not str or not uri or not _valid_timeout(timeout_s):
            raise DispatcherError() from None
        conn = await self._connection(server_id)
        return await self._request(conn, "resources/read", {"uri": uri}, timeout_s)

    async def shutdown(self) -> None:
        self._closed = True
        connections, self._connections = list(self._connections.values()), {}
        await asyncio.gather(*(self._discard(conn) for conn in connections))

    # -- connections --------------------------------------------------------------------------

    async def _connection(self, server_id: str) -> _Connection:
        spec = self._servers.get(server_id) if type(server_id) is str else None
        if spec is None or self._closed:
            raise DispatcherError() from None
        lock = self._spawn_locks.setdefault(server_id, asyncio.Lock())
        async with lock:
            conn = self._connections.get(server_id)
            if conn is not None and not conn.dead and conn.process.returncode is None:
                return conn
            if conn is not None:
                self._connections.pop(server_id, None)
                await self._discard(conn)
            conn = await self._spawn(server_id, spec)
            self._connections[server_id] = conn
            return conn

    def _environment(self, server_id: str, spec: ServerSpec) -> dict[str, str]:
        env = {k: v for k, v in self._base_env.items() if k.upper() in _ENV_ALLOWLIST}
        env.update(spec.env)
        for name in spec.credentials:  # looked up now, handed to this child only
            secret = self._credentials(server_id, name)
            if type(secret) is not str:
                raise DispatcherError() from None
            env[name] = secret
        return env

    async def _spawn(self, server_id: str, spec: ServerSpec) -> _Connection:
        try:
            env = self._environment(server_id, spec)
            # Refuses, before any process exists, a server that must be confined and cannot be.
            launch = confine(
                spec.command,
                spec.args,
                env,
                spec.confinement,
                protected=self._protected,
                cwd=spec.cwd,
            )
            process = await asyncio.create_subprocess_exec(
                launch.command,
                *launch.args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=dict(launch.env),
                cwd=spec.cwd,
                limit=MAX_FRAME_BYTES,
            )
        except DispatcherError:
            raise
        except ConfinementError:
            raise DispatcherError() from None
        except Exception:
            raise DispatcherError() from None
        conn = _Connection(server_id, process)
        conn.reader = asyncio.create_task(self._read_loop(conn))
        try:
            await self._request(
                conn,
                "initialize",
                {
                    "protocolVersion": SUPPORTED_PROTOCOL_VERSIONS[0],
                    # No sampling, elicitation, or roots: the gateway never offers them.
                    "capabilities": {},
                    "clientInfo": {"name": "cloakroom-gateway", "version": "0.1.0"},
                },
                self._startup_timeout,
            )
            await self._send(
                conn, encode({"jsonrpc": "2.0", "method": "notifications/initialized"})
            )
        except BaseException as error:
            await self._discard(conn)
            if isinstance(error, DispatcherError | asyncio.CancelledError):
                raise
            raise DispatcherError() from None
        return conn

    async def _discard(self, conn: _Connection) -> None:
        """Tear one connection down completely: pending calls, process, reader, helpers."""
        self._fail_pending(conn)
        process = conn.process
        with suppress(Exception):
            if process.stdin is not None:
                process.stdin.close()
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                async with asyncio.timeout(_SHUTDOWN_GRACE_SECONDS):
                    await process.wait()
            except TimeoutError:
                with suppress(ProcessLookupError):
                    process.kill()
                with suppress(Exception):
                    await process.wait()
        for task in [conn.reader, *conn.tasks]:
            if task is not None and task is not asyncio.current_task():
                task.cancel()
                with suppress(asyncio.CancelledError, Exception):
                    await task
        if self._connections.get(conn.server_id) is conn:
            del self._connections[conn.server_id]

    # -- wire ---------------------------------------------------------------------------------

    def _fail_pending(self, conn: _Connection) -> None:
        conn.dead = True
        pending, conn.pending = conn.pending, {}
        for item in pending.values():
            if not item.future.done():
                item.future.set_exception(
                    UncertainOutcomeError() if item.mutating else DispatcherError()
                )

    async def _send(self, conn: _Connection, frame: bytes) -> None:
        stdin = conn.process.stdin
        if conn.dead or stdin is None:
            raise DispatcherError() from None
        try:
            async with conn.write_lock:
                stdin.write(frame)
                await stdin.drain()
        except (OSError, RuntimeError):
            self._fail_pending(conn)
            raise DispatcherError() from None

    async def _roundtrip(
        self,
        conn: _Connection,
        request_id: int,
        frame: bytes,
        timeout_s: float,
        *,
        mutating: bool,
    ) -> Mapping[str, Any]:
        fail: type[DispatcherError] = UncertainOutcomeError if mutating else DispatcherError
        future: asyncio.Future[Mapping[str, Any]] = asyncio.get_running_loop().create_future()
        if conn.dead:
            raise DispatcherError() from None  # nothing was sent: a certain non-dispatch
        conn.pending[request_id] = _Pending(future, mutating)
        try:
            await self._send(conn, frame)
        except DispatcherError:
            conn.pending.pop(request_id, None)
            if future.done():
                future.exception()  # consumed: the failure is reported below
            raise fail() from None  # bytes may have reached the server
        try:
            async with asyncio.timeout(timeout_s):
                return await future
        except TimeoutError:
            conn.pending.pop(request_id, None)
            await self._cancel(conn, request_id)
            raise fail() from None
        except asyncio.CancelledError:
            conn.pending.pop(request_id, None)
            self._spawn_task(conn, self._cancel(conn, request_id))
            raise

    async def _cancel(self, conn: _Connection, request_id: int) -> None:
        with suppress(DispatcherError):
            await self._send(
                conn,
                encode(
                    {
                        "jsonrpc": "2.0",
                        "method": "notifications/cancelled",
                        "params": {"requestId": request_id, "reason": "gateway timeout"},
                    }
                ),
            )

    async def _request(
        self, conn: _Connection, method: str, params: Mapping[str, Any], timeout_s: float
    ) -> dict[str, Any]:
        request_id = conn.new_id()
        frame = encode({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        reply = await self._roundtrip(conn, request_id, frame, timeout_s, mutating=False)
        return _result(reply, mutating=False)

    def _spawn_task(self, conn: _Connection, coroutine: Any) -> None:
        task: asyncio.Task[None] = asyncio.create_task(coroutine)
        conn.tasks.add(task)
        task.add_done_callback(conn.tasks.discard)

    async def _read_loop(self, conn: _Connection) -> None:
        stdout = conn.process.stdout
        assert stdout is not None
        try:
            while True:
                line = await stdout.readline()
                if not line or not line.endswith(b"\n"):
                    break
                self._on_message(conn, decode_downstream_frame(line))
        except (FrameError, ValueError, OSError):
            pass  # a malformed or oversized frame ends the connection
        finally:
            self._fail_pending(conn)
            with suppress(ProcessLookupError):
                if conn.process.returncode is None:
                    conn.process.kill()

    def _on_message(self, conn: _Connection, message: Message) -> None:
        if message.kind == "response":
            item = conn.pending.pop(message.id, None) if type(message.id) is int else None
            if item is not None and not item.future.done():
                item.future.set_result(message.body)
        elif message.kind == "request":
            if message.method in BLOCKED_METHODS:
                reply = capability_blocked_frame(message.id)
            elif message.method == "ping":
                reply = encode({"jsonrpc": "2.0", "id": message.id, "result": {}})
            else:
                reply = error_frame(message.id, METHOD_NOT_FOUND, "Method not found.")
            self._spawn_task(conn, self._reply(conn, reply))
        elif message.method == "notifications/progress" and self._on_progress is not None:
            clean = sanitize_progress(message.params)
            if clean is not None:
                self._on_progress(conn.server_id, clean)
        elif message.method == "notifications/tools/list_changed" and self._on_tools_changed:
            self._on_tools_changed(conn.server_id)

    async def _reply(self, conn: _Connection, frame: bytes) -> None:
        with suppress(DispatcherError):
            await self._send(conn, frame)


def _valid_timeout(value: object) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value > 0
    )


def _result(reply: Mapping[str, Any], *, mutating: bool) -> dict[str, Any]:
    if "error" in reply:
        error = reply["error"]
        raise DownstreamError(error if type(error) is dict else {})
    result = reply.get("result")
    if type(result) is not dict:
        raise (UncertainOutcomeError if mutating else DispatcherError)() from None
    return result


__all__ = [
    "ClientPool",
    "DownstreamError",
    "ServerSpec",
    "UncertainOutcomeError",
]
