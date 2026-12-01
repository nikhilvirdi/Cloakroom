"""cloakd: the single per-user daemon multiplexing host sessions onto one pipeline."""

from __future__ import annotations

import argparse
import asyncio
import re
import sys
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.errors import ErrorCode, GatewayError
from cloakroom.gateway import uds_ipc
from cloakroom.gateway._frames import FrameError, decode_object, encode
from cloakroom.gateway.daemon_lock import DaemonLock, ensure_private_directory
from cloakroom.gateway.protocol import (
    GATEWAY_ERROR,
    PipelineHandler,
    ProtocolError,
    ProtocolRouter,
    RequestContext,
    Session,
    notification_frame,
)
from cloakroom.ports.payload import CanonicalPayload

PROTOCOL = 1
HELLO_TIMEOUT_SECONDS = 5.0
_HOST = re.compile(r"[A-Za-z0-9._-]{1,64}")


class UnavailableHandler:
    """Fail-closed stand-in until the pipeline is wired: nothing is listed or executed."""

    @staticmethod
    def _blocked() -> ProtocolError:
        return ProtocolError(
            GATEWAY_ERROR, "The execution pipeline is unavailable.", ErrorCode.POLICY_BLOCKED
        )

    async def list_tools(self, ctx: RequestContext) -> dict[str, Any]:
        return {"tools": []}

    async def call_tool(
        self, ctx: RequestContext, name: str, arguments: CanonicalPayload
    ) -> dict[str, Any]:
        raise self._blocked()

    async def list_resources(self, ctx: RequestContext) -> dict[str, Any]:
        return {"resources": []}

    async def read_resource(self, ctx: RequestContext, uri: str) -> dict[str, Any]:
        raise self._blocked()

    async def list_prompts(self, ctx: RequestContext) -> dict[str, Any]:
        return {"prompts": []}

    async def get_prompt(
        self, ctx: RequestContext, name: str, arguments: Mapping[str, str]
    ) -> dict[str, Any]:
        raise self._blocked()

    async def on_notification(
        self, session: Session, method: str, params: Mapping[str, Any]
    ) -> None:
        return None

    async def session_closed(self, session_id: str) -> None:
        return None


class _Outbox:
    """Serialize writes so concurrent replies never interleave on one connection."""

    def __init__(self, writer: asyncio.StreamWriter) -> None:
        self._writer = writer
        self._lock = asyncio.Lock()

    async def send(self, frame: bytes) -> None:
        async with self._lock:
            self._writer.write(frame)
            await self._writer.drain()


class CloakDaemon:
    """Own the lock and endpoint; give each connection a daemon-minted session id."""

    def __init__(
        self,
        paths: RuntimePaths,
        handler: PipelineHandler,
        *,
        verify_peer: uds_ipc.PeerVerifier | None = None,
        hello_timeout: float = HELLO_TIMEOUT_SECONDS,
    ) -> None:
        self._paths = paths
        self._router = ProtocolRouter(handler)
        self._handler = handler
        self._verify_peer = verify_peer
        self._hello_timeout = hello_timeout
        self._lock = DaemonLock(paths.daemon_lock)
        self._server: uds_ipc.IpcServer | None = None
        self._live: dict[str, tuple[Session, _Outbox]] = {}
        self._connections: set[asyncio.Task[None]] = set()

    @property
    def session_ids(self) -> frozenset[str]:
        return frozenset(self._live)

    async def start(self) -> None:
        """Take the exclusive lock, then listen. A second daemon fails closed here."""
        ensure_private_directory(self._paths.run_dir)
        self._lock.acquire()
        try:
            self._server = await uds_ipc.serve(
                self._paths.ipc_address, self._on_connection, verify_peer=self._verify_peer
            )
        except BaseException:
            self._lock.release()
            raise

    async def stop(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.close()
        for task in list(self._connections):
            task.cancel()
        for task in list(self._connections):
            with suppress(asyncio.CancelledError, Exception):
                await task
        if server is not None:
            with suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), 2.0)
        self._lock.release()

    async def notify_tools_changed(self) -> None:
        """Tell every initialized host session to re-list tools."""
        frame = notification_frame("notifications/tools/list_changed")
        for session, outbox in list(self._live.values()):
            if session.initialized:
                with suppress(Exception):
                    await outbox.send(frame)

    # -- connections --------------------------------------------------------------------------

    async def _on_connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._connections.add(task)
        session: Session | None = None
        frames: set[asyncio.Task[None]] = set()
        try:
            session = await self._handshake(reader)
            outbox = _Outbox(writer)
            self._live[session.session_id] = (session, outbox)
            await outbox.send(encode({"cloakd": PROTOCOL, "session": session.session_id}))
            while True:
                line = await reader.readline()
                if not line.endswith(b"\n"):
                    break
                frame_task = asyncio.create_task(self._serve_frame(session, outbox, line))
                frames.add(frame_task)
                frame_task.add_done_callback(frames.discard)
        except (GatewayError, FrameError, ValueError, OSError, TimeoutError):
            pass  # a bad hello, an oversized frame, or a dropped peer ends only this session
        finally:
            for frame_task in list(frames):
                frame_task.cancel()
            if session is not None:
                self._live.pop(session.session_id, None)
                with suppress(Exception):
                    await self._handler.session_closed(session.session_id)
            writer.close()
            with suppress(Exception):
                await writer.wait_closed()
            if task is not None:
                self._connections.discard(task)

    async def _handshake(self, reader: asyncio.StreamReader) -> Session:
        async with asyncio.timeout(self._hello_timeout):
            hello = decode_object(await reader.readline())
        info = hello.get("hello")
        host = info.get("host") if type(info) is dict else None
        if hello.get("cloakd") != PROTOCOL or type(host) is not str or not _HOST.fullmatch(host):
            raise GatewayError() from None
        return Session(uuid4().hex, host)

    async def _serve_frame(self, session: Session, outbox: _Outbox, line: bytes) -> None:
        try:
            reply = await self._router.handle(session, line)
            if reply is not None:
                await outbox.send(reply)
        except (asyncio.CancelledError, OSError):
            return


async def run_daemon(paths: RuntimePaths, handler: PipelineHandler) -> None:
    """Serve until cancelled. Dev C's composition root calls this with the real pipeline."""
    daemon = CloakDaemon(paths, handler)
    await daemon.start()
    try:
        await asyncio.Event().wait()
    finally:
        await daemon.stop()


def main(argv: Sequence[str] | None = None) -> int:
    """Run cloakd. Exit 3 when another daemon already holds the lock."""
    parser = argparse.ArgumentParser(prog="cloakd")
    parser.add_argument("--root", type=Path, default=None, help="runtime profile directory")
    args = parser.parse_args(argv)
    paths = RuntimePaths() if args.root is None else RuntimePaths(args.root.absolute())
    try:
        asyncio.run(run_daemon(paths, UnavailableHandler()))
    except GatewayError:
        print("cloakd: another daemon is running or the runtime is unusable", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 0
    return 0
