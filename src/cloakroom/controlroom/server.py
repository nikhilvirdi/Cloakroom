"""Loopback-only uvicorn wrapper for the Control Room, embedded by cloakd (wired in C-03)."""

from __future__ import annotations

import asyncio
import ipaddress
from contextlib import suppress
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from cloakroom.controlroom.api import ControlRoomDeps, create_app
from cloakroom.controlroom.auth import Authenticator
from cloakroom.errors import GatewayError

DEFAULT_PORT = 8765


class ControlRoomServer:
    """Run the app on 127.0.0.1 only, with no access log and no server banner."""

    def __init__(self, app: FastAPI, auth: Authenticator, *, host: str, port: int) -> None:
        self.app = app
        self.auth = auth
        self.host = host
        self.port = port
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task[None] | None = None

    async def start(self, startup_timeout: float = 10.0) -> None:
        config = uvicorn.Config(
            self.app,
            host=self.host,
            port=self.port,
            log_level="warning",
            access_log=False,  # request lines can carry ids; secrets never travel in URLs anyway
            server_header=False,
            lifespan="off",
            ws="none",
        )
        server = uvicorn.Server(config)
        self._server = server
        self._task = asyncio.create_task(server.serve())
        async with asyncio.timeout(startup_timeout):
            while not server.started:
                if self._task.done():
                    raise GatewayError() from None
                await asyncio.sleep(0.02)

    async def stop(self) -> None:
        server, task = self._server, self._task
        self._server = self._task = None
        self.auth.revoke_all()
        if server is not None:
            server.should_exit = True
        if task is not None:
            with suppress(asyncio.CancelledError, Exception):
                async with asyncio.timeout(5.0):
                    await task


def build_control_room(
    deps: ControlRoomDeps,
    *,
    secret_path: Path,
    port: int = DEFAULT_PORT,
    host: str = "127.0.0.1",
    auth: Authenticator | None = None,
) -> ControlRoomServer:
    """Create the server and write a fresh one-time bootstrap secret to ``secret_path``."""
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback or not (0 < port < 65536):
        raise GatewayError() from None
    authenticator = auth or Authenticator()
    authenticator.issue_bootstrap_secret(secret_path)
    hosts = (f"{host}:{port}", f"localhost:{port}")
    return ControlRoomServer(
        create_app(deps, authenticator, hosts), authenticator, host=host, port=port
    )
