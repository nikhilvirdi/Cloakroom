"""Thin stdio bridge for ``cloak serve --stdio``: host stdin/stdout to the cloakd endpoint.

Standard output carries only JSON-RPC frames produced by the daemon. Everything the shim
itself has to say goes to standard error as a static message.
"""

from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO, TextIO

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.errors import GatewayError
from cloakroom.gateway import uds_ipc
from cloakroom.gateway._frames import MAX_FRAME_BYTES, FrameError, decode_object, encode
from cloakroom.gateway.daemon import HELLO_TIMEOUT_SECONDS, PROTOCOL

CONNECT_TIMEOUT_SECONDS = 10.0
EOF_DRAIN_SECONDS = 0.25  # after host EOF, keep relaying replies until the daemon goes quiet
_POLL_SECONDS = 0.05

Spawner = Callable[[RuntimePaths], None]


def spawn_daemon(paths: RuntimePaths) -> None:
    """Start cloakd detached from this process. A losing racer exits on the daemon lock."""
    command = [sys.executable, "-m", "cloakroom.gateway.cloakd", "--root", str(paths.root)]
    options: dict[str, object] = {}
    if sys.platform == "win32":
        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        options["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000
    else:
        options["start_new_session"] = True
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **options,  # type: ignore[call-overload]
    )


async def _connect(
    paths: RuntimePaths, spawn: Spawner | None, timeout: float
) -> uds_ipc.Connection:
    deadline = time.monotonic() + timeout
    spawned = False
    while True:
        try:
            return await uds_ipc.connect(paths.ipc_address)
        except GatewayError:
            if time.monotonic() >= deadline:
                raise
            if spawn is not None and not spawned:
                spawned = True
                spawn(paths)
            await asyncio.sleep(_POLL_SECONDS)


def _pump_stdin(
    stdin: BinaryIO, loop: asyncio.AbstractEventLoop, queue: asyncio.Queue[bytes]
) -> None:
    """Read host frames on a daemon thread so a blocked read can never hold the process open."""

    def put(item: bytes) -> None:
        with suppress(RuntimeError):  # loop already closed at shutdown
            loop.call_soon_threadsafe(queue.put_nowait, item)

    try:
        while True:
            line = stdin.readline(MAX_FRAME_BYTES + 1)
            if line and not line.endswith(b"\n") and len(line) <= MAX_FRAME_BYTES:
                line += b"\n"  # a final frame without a trailing newline
            put(line)
            if not line or len(line) > MAX_FRAME_BYTES:
                return
    except (OSError, ValueError):
        put(b"")


async def _handshake(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, host: str) -> None:
    writer.write(encode({"cloakd": PROTOCOL, "hello": {"host": host}}))
    await writer.drain()
    async with asyncio.timeout(HELLO_TIMEOUT_SECONDS):
        reply = decode_object(await reader.readline())
    if reply.get("cloakd") != PROTOCOL or type(reply.get("session")) is not str:
        raise GatewayError() from None


async def run_shim(
    paths: RuntimePaths,
    host: str,
    *,
    stdin: BinaryIO,
    stdout: BinaryIO,
    stderr: TextIO,
    spawn: Spawner | None = spawn_daemon,
    connect_timeout: float = CONNECT_TIMEOUT_SECONDS,
) -> int:
    """Bridge one host until it closes stdin or the daemon goes away."""
    try:
        reader, writer = await _connect(paths, spawn, connect_timeout)
    except (GatewayError, OSError, TimeoutError):
        print("cloak: cannot reach cloakd", file=stderr)
        return 1
    try:
        await _handshake(reader, writer, host)
    except (GatewayError, FrameError, OSError, TimeoutError):
        writer.close()
        print("cloak: cannot reach cloakd", file=stderr)
        return 1

    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[bytes] = asyncio.Queue()
    threading.Thread(target=_pump_stdin, args=(stdin, loop, queue), daemon=True).start()

    async def to_daemon() -> int:
        while True:
            line = await queue.get()
            if not line:
                return 0  # host closed stdin
            if len(line) > MAX_FRAME_BYTES:
                print("cloak: frame too large", file=stderr)
                return 1
            writer.write(line)
            await writer.drain()

    last_frame = time.monotonic()

    async def to_host() -> int:
        nonlocal last_frame
        while True:
            line = await reader.readline()
            last_frame = time.monotonic()
            if not line:
                print("cloak: cloakd closed the connection", file=stderr)
                return 1
            try:
                frame = decode_object(line)
            except FrameError:
                print("cloak: dropped a malformed daemon frame", file=stderr)
                continue
            if frame.get("jsonrpc") != "2.0":
                continue
            stdout.write(line)
            stdout.flush()

    tasks = [asyncio.create_task(to_daemon()), asyncio.create_task(to_host())]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        status = 1
        for task in done:
            with suppress(Exception):
                status = task.result()
        if tasks[0] in done and status == 0 and not tasks[1].done():
            while time.monotonic() - last_frame < EOF_DRAIN_SECONDS and not tasks[1].done():
                await asyncio.sleep(EOF_DRAIN_SECONDS / 5)
        return status
    except (OSError, ConnectionError):
        print("cloak: connection to cloakd failed", file=stderr)
        return 1
    finally:
        for task in tasks:
            task.cancel()
        writer.close()
        with suppress(Exception):
            await writer.wait_closed()


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point behind ``cloak serve --stdio``."""
    parser = argparse.ArgumentParser(prog="cloak serve")
    parser.add_argument("--stdio", action="store_true", default=True)
    parser.add_argument("--host", default="default", help="host profile name")
    parser.add_argument("--root", type=Path, default=None, help="runtime profile directory")
    args = parser.parse_args(argv)
    paths = RuntimePaths() if args.root is None else RuntimePaths(args.root.absolute())
    try:
        return asyncio.run(
            run_shim(
                paths,
                args.host,
                stdin=sys.stdin.buffer,
                stdout=sys.stdout.buffer,
                stderr=sys.stderr,
            )
        )
    except KeyboardInterrupt:
        return 130
