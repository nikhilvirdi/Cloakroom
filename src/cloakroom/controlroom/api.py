"""Authenticated REST and SSE endpoints for the four Control Room views.

Every route consumes injected ports and callbacks. Responses are JSON or an event stream; the
page renders them with ``textContent`` only, so nothing returned here is ever parsed as HTML.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from cloakroom.controlroom.approvals import APPROVER, ControlRoomApprovals
from cloakroom.controlroom.auth import (
    CSRF_HEADER,
    SESSION_COOKIE,
    UNSAFE_METHODS,
    Authenticator,
    SecurityMiddleware,
    Session,
)
from cloakroom.controlroom.events import EventBus
from cloakroom.controlroom.hooks import (
    Decloaker,
    PinSource,
    RollbackNotifier,
    TaintControl,
)
from cloakroom.controlroom.observability import MetricsRecorder, register_observability
from cloakroom.errors import CloakroomError
from cloakroom.ports import (
    DeclassificationGrant,
    LedgerPort,
    PinStatus,
    RegistryPort,
    ReversibilityClass,
    SnapshotPort,
    WalEntry,
    WalStatus,
)

_log = logging.getLogger("cloakroom.controlroom")
STATIC = Path(__file__).parent / "static"
_HANDLE = re.compile(r"\[([A-Z_]+)_(\d+)\]")
NEVER_REVEAL = frozenset({"SECRET"})  # secrets are never shown, not even locally
MAX_REVEALS = 256
MAX_GRANT_SECONDS = 3600


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class LoginBody(_Body):
    secret: str = Field(min_length=1, max_length=256)


class DecisionBody(_Body):
    id: str = Field(min_length=1, max_length=64)
    approved: bool
    hash: str = Field(min_length=64, max_length=64)


class BatchBody(_Body):
    ids: list[str] = Field(min_length=1, max_length=50)
    approved: bool
    hashes: dict[str, str]


class UndoBody(_Body):
    tx_id: str = Field(min_length=1, max_length=64)


class EntryBody(_Body):
    entry_id: str = Field(min_length=1, max_length=64)


class TaintBody(_Body):
    session_id: str = Field(min_length=1, max_length=64)
    source_id: str = Field(min_length=1, max_length=128)


class ResetBody(_Body):
    session_id: str = Field(min_length=1, max_length=64)


class GrantBody(_Body):
    session_id: str = Field(min_length=1, max_length=64)
    scope: Literal["single_action", "destination", "source"]
    target_value: str = Field(min_length=1, max_length=512)
    ttl_seconds: int = Field(ge=1, le=MAX_GRANT_SECONDS)


class PinBody(_Body):
    server_id: str = Field(min_length=1, max_length=64)
    tool_name: str = Field(min_length=1, max_length=128)


@dataclass(slots=True)
class ControlRoomDeps:
    """Everything the Control Room is allowed to touch."""

    ledger: LedgerPort
    snapshots: SnapshotPort
    registry: RegistryPort
    approvals: ControlRoomApprovals
    bus: EventBus
    taint: TaintControl | None = None
    pins: PinSource | None = None
    decloak: Decloaker | None = None
    notifier: RollbackNotifier | None = None
    metrics: MetricsRecorder | None = None


def entry_view(entry: WalEntry) -> dict[str, Any]:
    """Metadata only: no arguments, no results, no checksums beyond a short prefix."""
    return {
        "seq_no": entry.seq_no,
        "entry_id": entry.entry_id,
        "session_id": entry.session_id,
        "tx_id": entry.tx_id,
        "tool_id": entry.tool_id,
        "r_class": entry.reversibility_class.value,
        "sink_class": entry.sink_class.value,
        "status": entry.status.value,
        "taint_in": list(entry.taint_sources_in),
        "taint_out": list(entry.taint_sources_out),
        "undoable": (
            entry.status is WalStatus.COMMITTED
            and entry.reversibility_class is ReversibilityClass.R2
            and entry.pre_snapshot_ref is not None
        ),
        "payload_hash": (entry.hydrated_payload_hash or "")[:16],
    }


def decloak_text(text: str, session_id: str, decloaker: Decloaker | None) -> tuple[str, int, int]:
    """Replace handles with local values, except secrets. Returns text, shown, withheld."""
    shown = withheld = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal shown, withheld
        if decloaker is None or match.group(1) in NEVER_REVEAL or shown >= MAX_REVEALS:
            withheld += 1
            return match.group(0)
        try:
            value = decloaker.reveal(session_id, match.group(0))
        except Exception:
            value = None
        if type(value) is not str:
            withheld += 1
            return match.group(0)
        shown += 1
        return value

    return _HANDLE.sub(replace, text), shown, withheld


def _error(status: int, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail=message)


def create_app(
    deps: ControlRoomDeps,
    auth: Authenticator,
    allowed_hosts: tuple[str, ...],
    *,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FastAPI:
    """Build the Control Room application behind the security middleware."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SecurityMiddleware, allowed_hosts=allowed_hosts)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, __: RequestValidationError) -> JSONResponse:
        return JSONResponse({"error": "invalid request"}, status_code=422)  # never echoes input

    @app.exception_handler(HTTPException)
    async def refused(_: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse({"error": str(exc.detail)}, status_code=exc.status_code)

    def operator(request: Request) -> Session:
        session = auth.session_for(request.cookies.get(SESSION_COOKIE))
        if session is None:
            raise _error(401, "authentication required")
        if request.method in UNSAFE_METHODS and not auth.csrf_valid(
            session, request.headers.get(CSRF_HEADER)
        ):
            raise _error(403, "csrf token required")
        return session

    guard = Depends(operator)
    register_observability(app, deps.metrics or MetricsRecorder(), operator)

    # -- static shell (carries no data, so it needs no session) ---------------------------------

    def asset(name: str, media: str) -> Callable[[], Response]:
        def serve() -> Response:
            return FileResponse(STATIC / name, media_type=media)

        return serve

    app.add_api_route("/", asset("index.html", "text/html; charset=utf-8"), include_in_schema=False)
    app.add_api_route("/app.js", asset("app.js", "text/javascript; charset=utf-8"))
    app.add_api_route("/styles.css", asset("styles.css", "text/css; charset=utf-8"))

    # -- session --------------------------------------------------------------------------------

    @app.post("/api/login")
    async def login(body: LoginBody) -> Response:
        exchanged = auth.exchange(body.secret)
        if exchanged is None:
            raise _error(401, "invalid or expired secret")
        token, session = exchanged
        response = JSONResponse({"csrf": session.csrf})
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=int(auth.session_ttl_seconds),
            httponly=True,
            samesite="strict",
            path="/",
        )
        return response

    @app.post("/api/logout")
    async def logout(request: Request, _: Session = guard) -> Response:
        auth.revoke(request.cookies.get(SESSION_COOKIE))
        response = JSONResponse({"ok": True})
        response.delete_cookie(SESSION_COOKIE, path="/")
        return response

    @app.get("/api/session")
    async def whoami(session: Session = guard) -> dict[str, str]:
        return {"csrf": session.csrf}

    @app.get("/api/events")
    async def events(request: Request, _: Session = guard) -> StreamingResponse:
        async def stream() -> AsyncIterator[str]:
            yield ": connected\n\n"
            with deps.bus.subscribe() as queue:
                while not await request.is_disconnected():
                    try:
                        kind, data = await asyncio.wait_for(queue.get(), 15.0)
                    except TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    yield f"event: {kind}\ndata: {json.dumps(data)}\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    # -- view 1: approval cards -----------------------------------------------------------------

    @app.get("/api/approvals")
    async def approvals(_: Session = guard) -> dict[str, Any]:
        cards = []
        for card in deps.approvals.pending():
            call = card.challenge.call
            request = call.request
            cards.append(
                {
                    "id": card.entry_id,
                    "tool_id": f"{request.server_id}.{request.tool_name}",
                    "r_class": request.reversibility_class.value,
                    "sink_class": request.sink_class.value,
                    "tx_id": request.tx_id,
                    "session_id": request.session_id,
                    "expires_at": card.challenge.expires_at.isoformat(),
                    "hash": card.payload_hash,
                    "preview": card.preview.escaped_plain_text,
                    "destinations": list(card.context.destinations),
                    "flags": list(card.context.destination_flags),
                    "taint_lineage": list(card.context.taint_lineage),
                    "reason": card.context.reason_code,
                    "batchable": request.reversibility_class is ReversibilityClass.R2,
                }
            )
        return {"cards": cards}

    @app.post("/api/approvals/decision")
    async def decision(body: DecisionBody, _: Session = guard) -> dict[str, bool]:
        if not deps.approvals.decide(body.id, body.approved, body.hash):
            raise _error(409, "card is gone or does not match what was shown")
        return {"ok": True}

    @app.post("/api/approvals/batch")
    async def batch(body: BatchBody, _: Session = guard) -> dict[str, Any]:
        result = deps.approvals.decide_batch(body.ids, body.approved, body.hashes)
        if not all(result.values()):
            raise _error(409, "batch rejected: only matching untrusted R2 writes may be batched")
        return {"ok": True, "decided": len(result)}

    # -- view 2: timeline, verified undo, conflict diff -----------------------------------------

    @app.get("/api/timeline")
    async def timeline(limit: int = 50, before: int | None = None, _: Session = guard) -> Any:
        try:
            rows = deps.ledger.recent_entries(limit, before)
        except CloakroomError:
            raise _error(503, "ledger unavailable") from None
        return {"entries": [entry_view(row) for row in rows]}

    @app.post("/api/undo")
    async def undo(body: UndoBody, _: Session = guard) -> dict[str, Any]:
        """Operator undo: unrestricted by session, verified, LIFO, and never clobbering."""
        try:
            entries = deps.ledger.committed_r2_entries(body.tx_id)
        except CloakroomError:
            raise _error(503, "ledger unavailable") from None
        if not entries:
            return {"status": "NOTHING_TO_UNDO", "restored": 0}
        report = deps.snapshots.verify_and_restore_lifo(entries)
        if report.status == "COMPENSATED":
            for row_id in report.restored_entry_ids:
                deps.ledger.record_compensation(row_id, WalStatus.COMPENSATED)
            if deps.notifier is not None and report.synthetic_notice:
                for session_id in {e.session_id for e in entries}:
                    deps.notifier.rollback(session_id, report.synthetic_notice)
            deps.bus.publish("timeline", tx=body.tx_id)
            _log.info("operator undid transaction %s", body.tx_id)
            return {"status": "COMPENSATED", "restored": len(report.restored_entry_ids)}
        if report.status == "CONFLICT_STALE_STATE":
            return {"status": "CONFLICT_STALE_STATE", "diff": report.conflict_diff or ""}
        return {"status": "COMPENSATION_FAILED", "restored": len(report.restored_entry_ids)}

    # -- view 3: de-cloaked local view ----------------------------------------------------------

    @app.post("/api/decloak")
    async def decloak(body: EntryBody, _: Session = guard) -> dict[str, Any]:
        entry = deps.ledger.get_entry(body.entry_id)
        if entry is None:
            raise _error(404, "unknown entry")
        parts = {"arguments": entry.cloaked_args_json, "result": entry.cloaked_result_json or ""}
        out: dict[str, Any] = {"entry": entry_view(entry), "available": deps.decloak is not None}
        shown = withheld = 0
        for name, text in parts.items():
            plain, s, w = decloak_text(text, entry.session_id, deps.decloak)
            out[name] = {"cloaked": text, "local": plain}
            shown, withheld = shown + s, withheld + w
        out["revealed"], out["withheld"] = shown, withheld
        _log.info("operator viewed entry %s locally", entry.entry_id)  # ids only, never content
        return out

    # -- view 4: clean context, scoped declassification, pin re-approval --------------------------

    @app.get("/api/taint")
    async def taint(_: Session = guard) -> dict[str, Any]:
        if deps.taint is None:
            return {"connected": False, "sessions": []}
        sessions = []
        for session_id in deps.taint.sessions():
            sources = deps.taint.sources(session_id)
            sessions.append(
                {
                    "session_id": session_id,
                    "sources": [
                        {
                            "source_id": s.source_id,
                            "tool_id": s.tool_id,
                            "integrity": s.integrity.name,
                            "since": s.introduced_at.isoformat(),
                            "dismissed": s.dismissed_by_user,
                        }
                        for s in sources
                    ],
                }
            )
        return {"connected": True, "sessions": sessions}

    def taint_control() -> TaintControl:
        if deps.taint is None:
            raise _error(503, "taint control is not connected")
        return deps.taint

    @app.post("/api/taint/dismiss")
    async def dismiss(body: TaintBody, _: Session = guard) -> dict[str, bool]:
        taint_control().dismiss(body.session_id, body.source_id)
        deps.bus.publish("taint", session=body.session_id)
        return {"ok": True}

    @app.post("/api/taint/reset")
    async def reset(body: ResetBody, _: Session = guard) -> dict[str, bool]:
        taint_control().reset_clean_context(body.session_id)
        deps.bus.publish("taint", session=body.session_id)
        return {"ok": True}

    @app.post("/api/taint/grant")
    async def grant(body: GrantBody, _: Session = guard) -> dict[str, str]:
        grant_id = uuid4().hex
        taint_control().grant(
            body.session_id,
            DeclassificationGrant(
                grant_id,
                body.scope,
                body.target_value,
                clock() + timedelta(seconds=body.ttl_seconds),
                APPROVER,
            ),
        )
        deps.bus.publish("taint", session=body.session_id)
        return {"grant_id": grant_id}

    @app.get("/api/pins")
    async def pins(_: Session = guard) -> dict[str, Any]:
        if deps.pins is None:
            return {"connected": False, "drifts": []}
        return {
            "connected": True,
            "drifts": [
                {
                    "server_id": d.server_id,
                    "tool_name": d.tool_name,
                    "status": d.result.status.value,
                    "reasons": list(d.result.severity_reasons),
                    "diff": d.result.description_diff or "",
                    "can_accept": d.result.status is PinStatus.LOW_SEVERITY_DRIFT,
                }
                for d in deps.pins.drifts()
            ],
        }

    @app.post("/api/pins/accept")
    async def accept(body: PinBody, _: Session = guard) -> dict[str, str]:
        drift = next(
            (
                d
                for d in (deps.pins.drifts() if deps.pins else ())
                if (d.server_id, d.tool_name) == (body.server_id, body.tool_name)
            ),
            None,
        )
        if drift is None or drift.result.status is not PinStatus.LOW_SEVERITY_DRIFT:
            raise _error(409, "only a low-severity drift can be accepted; re-pin the rest")
        try:
            version = deps.registry.accept_pin(body.server_id, body.tool_name, APPROVER)
        except CloakroomError:
            raise _error(409, "pin could not be accepted") from None
        deps.bus.publish("pin", server=body.server_id)
        return {"version": version}

    return app
