"""Fail-closed MCP protocol router between a host session and the pipeline callback."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from cloakroom.errors import CloakroomError, ErrorCode, GatewayError
from cloakroom.gateway._frames import (
    FrameError,
    Message,
    decode_host_frame,
    encode,
    request_id_of,
)
from cloakroom.ports.payload import CanonicalPayload, render_lossless_json
from cloakroom.ports.types import RequestId

SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "cloakroom", "version": "0.1.0"}

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603
GATEWAY_ERROR = -32000

# Capabilities that would let a downstream server drive the host's model or user.
BLOCKED_METHODS = frozenset({"sampling/createMessage", "elicitation/create", "roots/list"})


class ProtocolError(GatewayError):
    """A request failure with a static, secret-free public description."""

    def __init__(
        self,
        rpc_code: int,
        public_message: str,
        error_code: ErrorCode | None = None,
    ) -> None:
        super().__init__()
        self.rpc_code = rpc_code
        self.error_code = error_code
        self.message = public_message


@dataclass(frozen=True, slots=True)
class RequestContext:
    """Who is asking: the daemon-minted session, never a host-supplied identity."""

    session_id: str
    request_id: RequestId
    host: str


@dataclass(eq=False)
class Session:
    """One host connection's protocol state."""

    session_id: str
    host: str
    initialized: bool = False
    protocol_version: str = ""
    inflight: dict[RequestId, asyncio.Task[Any]] = field(default_factory=dict)


class PipelineHandler(Protocol):
    """Pipeline entry points the router delegates to; Dev C wires the real implementation."""

    async def list_tools(self, ctx: RequestContext) -> dict[str, Any]: ...

    async def call_tool(
        self, ctx: RequestContext, name: str, arguments: CanonicalPayload
    ) -> dict[str, Any]: ...

    async def list_resources(self, ctx: RequestContext) -> dict[str, Any]: ...

    async def read_resource(self, ctx: RequestContext, uri: str) -> dict[str, Any]: ...

    async def list_prompts(self, ctx: RequestContext) -> dict[str, Any]: ...

    async def get_prompt(
        self, ctx: RequestContext, name: str, arguments: Mapping[str, str]
    ) -> dict[str, Any]: ...

    async def on_notification(
        self, session: Session, method: str, params: Mapping[str, Any]
    ) -> None: ...

    async def session_closed(self, session_id: str) -> None: ...


def sanitize_progress(params: object) -> dict[str, Any] | None:
    """Keep only the numeric progress fields; free text can carry injected instructions."""
    if type(params) is not dict:
        return None
    token = params.get("progressToken")
    if type(token) not in (str, int):
        return None
    clean: dict[str, Any] = {"progressToken": token}
    for name in ("progress", "total"):
        value = params.get(name)
        if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
            clean[name] = value
        elif name == "progress":
            return None
    return clean


def error_frame(
    request_id: RequestId | None,
    rpc_code: int,
    message: str,
    error_code: ErrorCode | None = None,
) -> bytes:
    """Build a JSON-RPC error with a static message and an optional host-facing code."""
    error: dict[str, Any] = {"code": rpc_code, "message": message}
    if error_code is not None:
        error["data"] = {"code": error_code.value}
    return encode({"jsonrpc": "2.0", "id": request_id, "error": error})


def capability_blocked_frame(request_id: RequestId | None) -> bytes:
    """Reply for sampling, elicitation, and roots requests, in either direction."""
    return error_frame(
        request_id,
        GATEWAY_ERROR,
        "Capability blocked by the gateway.",
        ErrorCode.PROTOCOL_CAPABILITY_BLOCKED,
    )


def notification_frame(method: str, params: Mapping[str, Any] | None = None) -> bytes:
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        body["params"] = dict(params)
    return encode(body)


def _public_error(error: Exception) -> tuple[int, str, ErrorCode | None]:
    if isinstance(error, ProtocolError):
        return error.rpc_code, error.message, error.error_code
    code = getattr(error, "code", None)
    if isinstance(code, ErrorCode) and isinstance(error, CloakroomError):
        return GATEWAY_ERROR, error.message, code
    return INTERNAL_ERROR, "Internal error.", None


def _string(params: Mapping[str, Any], name: str) -> str:
    value = params.get(name)
    if type(value) is not str or not value:
        raise ProtocolError(INVALID_PARAMS, "Invalid params.") from None
    return value


class ProtocolRouter:
    """Validate host frames and delegate allowed methods; anything else is refused."""

    def __init__(self, handler: PipelineHandler) -> None:
        self._handler = handler

    async def handle(self, session: Session, line: bytes) -> bytes | None:
        """Process one host frame and return the reply frame, if any."""
        try:
            message = decode_host_frame(line)
        except FrameError:
            return error_frame(None, PARSE_ERROR, "Parse error.")
        if message.kind == "response":
            return None  # the gateway never sends requests to the host
        if message.kind == "notification":
            await self._notification(session, message)
            return None
        request_id = message.id
        assert request_id is not None and message.method is not None
        task = asyncio.current_task()
        if task is not None:
            session.inflight[request_id] = task
        try:
            result = await self._dispatch(session, request_id, message)
            return encode({"jsonrpc": "2.0", "id": request_id, "result": result})
        except asyncio.CancelledError:
            raise
        except Exception as error:
            rpc_code, public, code = _public_error(error)
            return error_frame(request_id, rpc_code, public, code)
        finally:
            if session.inflight.get(request_id) is task:
                del session.inflight[request_id]

    async def _notification(self, session: Session, message: Message) -> None:
        method, params = message.method, message.params or {}
        if method == "notifications/initialized":
            if session.protocol_version:
                session.initialized = True
        elif method == "notifications/cancelled":
            try:
                task = session.inflight.get(request_id_of(params.get("requestId")))
            except FrameError:
                return
            if task is not None:
                task.cancel()
        elif method == "notifications/progress" and session.initialized:
            clean = sanitize_progress(params)
            if clean is not None:
                await self._handler.on_notification(session, method, clean)

    async def _dispatch(
        self, session: Session, request_id: RequestId, message: Message
    ) -> dict[str, Any]:
        method, params = message.method, message.params or {}
        if method == "initialize":
            return self._initialize(session, params)
        if method == "ping":
            return {}
        if method in BLOCKED_METHODS:
            raise ProtocolError(
                GATEWAY_ERROR,
                "Capability blocked by the gateway.",
                ErrorCode.PROTOCOL_CAPABILITY_BLOCKED,
            )
        if not session.initialized:
            raise ProtocolError(INVALID_REQUEST, "Session is not initialized.")
        ctx = RequestContext(session.session_id, request_id, session.host)
        match method:
            case "tools/list":
                return await self._handler.list_tools(ctx)
            case "tools/call":
                name = _string(params, "name")
                raw = params.get("arguments", {})
                if type(raw) is not dict:
                    raise ProtocolError(INVALID_PARAMS, "Invalid params.")
                exact = (message.lossless_params or {}).get("arguments", {})
                try:  # numbers keep their original spelling: only the lossless tree is rendered
                    arguments = CanonicalPayload(render_lossless_json(exact))
                except Exception:
                    raise ProtocolError(INVALID_PARAMS, "Invalid params.") from None
                return await self._handler.call_tool(ctx, name, arguments)
            case "resources/list":
                return await self._handler.list_resources(ctx)
            case "resources/read":
                return await self._handler.read_resource(ctx, _string(params, "uri"))
            case "prompts/list":
                return await self._handler.list_prompts(ctx)
            case "prompts/get":
                raw_args = params.get("arguments", {})
                if type(raw_args) is not dict or any(
                    type(key) is not str or type(value) is not str
                    for key, value in raw_args.items()
                ):
                    raise ProtocolError(INVALID_PARAMS, "Invalid params.")
                return await self._handler.get_prompt(ctx, _string(params, "name"), raw_args)
        raise ProtocolError(METHOD_NOT_FOUND, "Method not found.")

    @staticmethod
    def _initialize(session: Session, params: Mapping[str, Any]) -> dict[str, Any]:
        requested = params.get("protocolVersion")
        if session.protocol_version:
            raise ProtocolError(INVALID_REQUEST, "Session is already initialized.")
        if type(requested) is not str or type(params.get("clientInfo")) is not dict:
            raise ProtocolError(INVALID_PARAMS, "Invalid params.")
        session.protocol_version = (
            requested
            if requested in SUPPORTED_PROTOCOL_VERSIONS
            else SUPPORTED_PROTOCOL_VERSIONS[0]
        )
        session.initialized = False
        return {
            "protocolVersion": session.protocol_version,
            "capabilities": {
                "tools": {"listChanged": True},
                "resources": {},
                "prompts": {},
            },
            "serverInfo": dict(SERVER_INFO),
        }
