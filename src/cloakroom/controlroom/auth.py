"""Hardened local authentication for the Control Room.

The only credential that ever crosses a boundary in the clear is the one-time bootstrap
secret, which lives in an owner-only file and is typed by the operator. Exchanging it yields
an in-memory session: an ``HttpOnly`` same-site cookie plus a CSRF token kept in page memory.
Nothing secret appears in environment variables, command lines, URLs, or logs.
"""

from __future__ import annotations

import os
import secrets
import time
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from cloakroom.configuration.private_paths import _check_private, _create_private_directory
from cloakroom.errors import GatewayError

SESSION_COOKIE = "cr_session"
CSRF_HEADER = "x-csrf-token"
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
    "form-action 'self'"
)
SECURITY_HEADERS: dict[str, str] = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def _digest(value: str) -> bytes:
    return sha256(value.encode("utf-8")).digest()


@dataclass(slots=True, repr=False)
class Session:
    """An authenticated operator session. Held in memory only, and never printed."""

    token_hash: bytes
    csrf: str
    created: float
    last_seen: float


@dataclass(slots=True, repr=False)
class _Bootstrap:
    digest: bytes
    path: Path
    expires: float
    failures: int = 0


@dataclass(slots=True)
class Authenticator:
    """One-time bootstrap exchange and in-memory sessions."""

    clock: Callable[[], float] = time.monotonic
    secret_ttl_seconds: float = 3600.0
    session_ttl_seconds: float = 8 * 3600.0
    idle_ttl_seconds: float = 30 * 60.0
    max_failures: int = 5
    _bootstrap: _Bootstrap | None = field(default=None, repr=False)
    _sessions: dict[bytes, Session] = field(default_factory=dict, repr=False)

    # -- bootstrap secret -------------------------------------------------------------------

    def issue_bootstrap_secret(self, path: Path) -> None:
        """Write a fresh single-use secret to ``path`` (owner-only) and remember its hash.

        Issuing again replaces any earlier secret. The secret is returned to nobody: the
        operator reads it from the file.
        """
        self._discard_secret()
        path = path.absolute()
        secret = secrets.token_urlsafe(32)
        try:
            if not path.parent.exists():
                path.parent.parent.mkdir(parents=True, exist_ok=True)
            _create_private_directory(path.parent)
            _check_private(path.parent, directory=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            with suppress(FileNotFoundError):
                path.unlink()  # a stale secret from an earlier run is never reused
            fd = os.open(path, flags, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as handle:
                handle.write(secret + "\n")
            _check_private(path)
        except Exception:
            with suppress(OSError):
                path.unlink()
            raise GatewayError() from None
        self._bootstrap = _Bootstrap(_digest(secret), path, self.clock() + self.secret_ttl_seconds)

    def _discard_secret(self) -> None:
        pending, self._bootstrap = self._bootstrap, None
        if pending is not None:
            with suppress(OSError):
                pending.path.unlink()

    def exchange(self, presented: object) -> tuple[str, Session] | None:
        """Trade the bootstrap secret for a session cookie value, once.

        Any wrong guess counts; after ``max_failures`` or on expiry the secret is destroyed
        and a new one has to be issued.
        """
        pending = self._bootstrap
        if pending is None:
            return None
        if self.clock() >= pending.expires:
            self._discard_secret()
            return None
        if type(presented) is not str or not compare_digest(_digest(presented), pending.digest):
            pending.failures += 1
            if pending.failures >= self.max_failures:
                self._discard_secret()
            return None
        self._discard_secret()  # single use: success consumes it as well
        token = secrets.token_urlsafe(32)
        now = self.clock()
        session = Session(_digest(token), secrets.token_urlsafe(32), now, now)
        self._sessions[session.token_hash] = session
        return token, session

    # -- sessions ---------------------------------------------------------------------------

    def session_for(self, cookie: str | None) -> Session | None:
        if not cookie:
            return None
        key = _digest(cookie)
        session = self._sessions.get(key)
        if session is None:
            return None
        now = self.clock()
        if (
            now - session.created >= self.session_ttl_seconds
            or now - session.last_seen >= self.idle_ttl_seconds
        ):
            del self._sessions[key]
            return None
        session.last_seen = now
        return session

    def revoke(self, cookie: str | None) -> None:
        if cookie:
            self._sessions.pop(_digest(cookie), None)

    def revoke_all(self) -> None:
        self._sessions.clear()
        self._discard_secret()

    @staticmethod
    def csrf_valid(session: Session, presented: str | None) -> bool:
        return presented is not None and compare_digest(
            presented.encode("utf-8"), session.csrf.encode("utf-8")
        )


class SecurityMiddleware:
    """Reject foreign hosts, origins, and content types, and stamp every response."""

    def __init__(self, app: ASGIApp, allowed_hosts: Iterable[str]) -> None:
        self._app = app
        self._hosts = frozenset(host.lower() for host in allowed_hosts)
        self._origins = frozenset(f"http://{host}" for host in self._hosts)

    def _refusal(self, headers: Headers, method: str) -> JSONResponse | None:
        if headers.get("host", "").lower() not in self._hosts:
            return JSONResponse({"error": "forbidden host"}, status_code=403)  # DNS rebinding
        origin = headers.get("origin")
        if method in UNSAFE_METHODS:
            if origin is None or origin.lower() not in self._origins:
                return JSONResponse({"error": "forbidden origin"}, status_code=403)
            media = headers.get("content-type", "").split(";")[0].strip().lower()
            if media != "application/json":
                return JSONResponse({"error": "unsupported content type"}, status_code=415)
        elif origin is not None and origin.lower() not in self._origins:
            return JSONResponse({"error": "forbidden origin"}, status_code=403)
        if headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
            return JSONResponse({"error": "cross-site request"}, status_code=403)
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await self._app(scope, receive, send)
            return
        refusal = self._refusal(Headers(scope=scope), scope["method"])

        async def stamped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (k, v) for k, v in message.get("headers", []) if k.lower() not in _STAMPED
                ]
                headers += [(k.lower().encode(), v.encode()) for k, v in SECURITY_HEADERS.items()]
                message = {**message, "headers": headers}
            await send(message)

        if refusal is not None:
            await refusal(scope, receive, stamped)
            return
        await self._app(scope, receive, stamped)


_STAMPED = frozenset(name.lower().encode() for name in SECURITY_HEADERS)
