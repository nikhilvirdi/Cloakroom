"""Owner-only local IPC: a 0600 Unix socket, or a named pipe, with peer verification."""

from __future__ import annotations

import asyncio
import os
import stat
import struct
import sys
from collections.abc import Awaitable, Callable
from contextlib import suppress
from importlib import import_module
from typing import Any, cast

from cloakroom.errors import GatewayError
from cloakroom.gateway._frames import MAX_FRAME_BYTES

Connection = tuple[asyncio.StreamReader, asyncio.StreamWriter]
ConnectionHandler = Callable[[asyncio.StreamReader, asyncio.StreamWriter], Awaitable[None]]
PeerVerifier = Callable[[Any], bool]

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SO_PEERCRED = 17  # Linux
_LOCAL_PEERCRED = 0x001  # macOS, at level SOL_LOCAL (0)


# -- peer credentials ------------------------------------------------------------------------


def _windows_user(pid: int) -> object:
    api = import_module("win32api")
    security = import_module("win32security")
    process = api.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    try:
        token = security.OpenProcessToken(process, security.TOKEN_QUERY)
        try:
            user, _ = security.GetTokenInformation(token, security.TokenUser)
            return user
        finally:
            token.Close()
    finally:
        process.Close()


def pipe_peer_is_current_user(endpoint: object) -> bool:
    """Compare the client process owner of a named-pipe transport with this process owner."""
    try:
        handle = cast(Any, endpoint).handle
        pid = import_module("win32pipe").GetNamedPipeClientProcessId(handle)
        return bool(_windows_user(pid) == _windows_user(os.getpid()))
    except Exception:
        return False


def socket_peer_uid(sock: Any) -> int | None:
    """Read the connected peer's effective uid from the kernel."""
    try:
        if sys.platform.startswith("linux"):
            _pid, uid, _gid = struct.unpack("3i", sock.getsockopt(1, _SO_PEERCRED, 12))
            return int(uid)
        if sys.platform == "darwin":
            _version, uid = struct.unpack("2I", sock.getsockopt(0, _LOCAL_PEERCRED, 76)[:8])
            return int(uid)
    except (OSError, struct.error):
        pass
    return None


def socket_peer_is_current_user(sock: object) -> bool:
    uid = socket_peer_uid(sock)
    return uid is not None and uid == cast(Any, os).getuid()


def _default_verifier() -> PeerVerifier:
    return pipe_peer_is_current_user if sys.platform == "win32" else socket_peer_is_current_user


# -- server ----------------------------------------------------------------------------------


class IpcServer:
    """Handle on a listening endpoint."""

    def __init__(self, servers: list[Any], cleanup: Callable[[], None] | None = None) -> None:
        self._servers = servers
        self._cleanup = cleanup

    def close(self) -> None:
        for server in self._servers:
            server.close()
        if self._cleanup is not None:
            self._cleanup()

    async def wait_closed(self) -> None:
        for server in self._servers:
            if hasattr(server, "wait_closed"):
                await server.wait_closed()


class _PeerCheckedProtocol(asyncio.StreamReaderProtocol):
    """Refuse a connection before any byte of it can be read."""

    def __init__(
        self,
        reader: asyncio.StreamReader,
        handler: ConnectionHandler,
        verifier: PeerVerifier,
    ) -> None:
        super().__init__(reader, handler)
        self._verifier = verifier

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        endpoint = transport.get_extra_info("pipe")
        try:
            allowed = self._verifier(endpoint)
        except Exception:
            allowed = False
        if not allowed:
            transport.abort() if hasattr(transport, "abort") else transport.close()
            return
        super().connection_made(transport)


async def serve(
    address: str,
    handler: ConnectionHandler,
    *,
    verify_peer: PeerVerifier | None = None,
    limit: int = MAX_FRAME_BYTES,
) -> IpcServer:
    """Listen at ``address``. The caller must already hold the daemon lock."""
    verifier = verify_peer or _default_verifier()
    loop = asyncio.get_running_loop()
    if sys.platform == "win32":
        start = getattr(loop, "start_serving_pipe", None)
        if start is None:
            raise GatewayError() from None

        def factory() -> asyncio.StreamReaderProtocol:
            return _PeerCheckedProtocol(asyncio.StreamReader(limit=limit), handler, verifier)

        try:
            return IpcServer(list(await start(factory, address)))
        except OSError:
            raise GatewayError() from None

    async def checked(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            allowed = verifier(writer.get_extra_info("socket"))
        except Exception:
            allowed = False
        if not allowed:
            writer.close()
            return
        await handler(reader, writer)

    try:
        with suppress(FileNotFoundError):
            existing = os.lstat(address)
            if not stat.S_ISSOCK(existing.st_mode):
                raise GatewayError() from None
            os.unlink(address)  # stale socket: the daemon lock proves nobody owns it
        previous = os.umask(0o177)
        try:
            server = await asyncio.start_unix_server(checked, path=address, limit=limit)
        finally:
            os.umask(previous)
        os.chmod(address, 0o600)
    except OSError:
        raise GatewayError() from None

    def remove() -> None:
        with suppress(OSError):
            os.unlink(address)

    return IpcServer([server], remove)


# -- client ----------------------------------------------------------------------------------


def _pipe_server_is_current_user(endpoint: object) -> bool:
    try:
        pid = import_module("win32pipe").GetNamedPipeServerProcessId(cast(Any, endpoint).handle)
        return bool(_windows_user(pid) == _windows_user(os.getpid()))
    except Exception:
        return False


async def connect(address: str, *, limit: int = MAX_FRAME_BYTES) -> Connection:
    """Open the daemon endpoint, verifying the listener belongs to this user."""
    loop = asyncio.get_running_loop()
    if sys.platform == "win32":
        reader = asyncio.StreamReader(limit=limit)
        protocol = asyncio.StreamReaderProtocol(reader)
        try:
            transport, _ = await cast(Any, loop).create_pipe_connection(lambda: protocol, address)
        except OSError:
            raise GatewayError() from None
        if not _pipe_server_is_current_user(transport.get_extra_info("pipe")):
            transport.abort()
            raise GatewayError() from None
        return reader, asyncio.StreamWriter(transport, protocol, reader, loop)
    try:
        reader, writer = await asyncio.open_unix_connection(address, limit=limit)
    except OSError:
        raise GatewayError() from None
    if not socket_peer_is_current_user(writer.get_extra_info("socket")):
        writer.close()
        raise GatewayError() from None
    return reader, writer
