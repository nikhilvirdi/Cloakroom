"""B-05: the Control Room's auth, CSRF, CSP, escaping, and four views against fake ports."""

from __future__ import annotations

import asyncio
import logging
import re
import socket
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from cloakroom.controlroom import (
    Authenticator,
    CardContext,
    ControlRoomApprovals,
    ControlRoomDeps,
    EventBus,
    PinDrift,
    build_control_room,
    create_app,
)
from cloakroom.controlroom import api as api_module
from cloakroom.controlroom.auth import CONTENT_SECURITY_POLICY, SESSION_COOKIE
from cloakroom.errors import GatewayError, LedgerError, RegistryError
from cloakroom.ports import (
    ApprovalChallenge,
    CanonicalPayload,
    DeclassificationGrant,
    HydratedPreview,
    Integrity,
    LedgerPort,
    PinStatus,
    PinVerificationResult,
    PolicyAction,
    PreparedCall,
    RegistryPort,
    ReversibilityClass,
    RollbackReport,
    SinkClass,
    SnapshotPort,
    TaintSource,
    ToolRequest,
    WalEntry,
    WalStatus,
)

HOST = "127.0.0.1:8765"
BASE = f"http://{HOST}"
XSS = '<img src=x onerror="alert(1)"><script>alert(2)</script>'


# -- fakes ---------------------------------------------------------------------------------------


def wal(
    seq: int,
    *,
    entry_id: str | None = None,
    tx: str = "tx-1",
    session: str = "session-1",
    status: WalStatus = WalStatus.COMMITTED,
    effect: ReversibilityClass = ReversibilityClass.R2,
    args: str = '{"to":"[EMAIL_1]"}',
    result: str | None = '{"ok":"[EMAIL_1] and [SECRET_1]"}',
) -> WalEntry:
    return WalEntry(
        seq,
        entry_id or f"{seq:032x}",
        session,
        tx,
        seq,
        "00-trace",
        None,
        "documents.write_note",
        "a" * 64,
        "b" * 64,
        effect,
        SinkClass.LOCAL_CLOSED,
        ("taint-in",),
        ("taint-out",),
        args,
        result,
        "c" * 64,
        "e" * 64 if effect is ReversibilityClass.R2 else None,
        "d" * 64,
        "f" * 64,
        status,
        "0" * 64,
        "1" * 64,
        b"sig",
    )


@dataclass
class FakeLedger:
    entries: list[WalEntry] = field(default_factory=list)
    compensated: list[tuple[str, WalStatus]] = field(default_factory=list)
    fail: bool = False

    def recent_entries(self, limit: int = 100, before_seq: int | None = None) -> list[WalEntry]:
        if self.fail:
            raise LedgerError()
        rows = [e for e in self.entries if before_seq is None or e.seq_no < before_seq]
        return sorted(rows, key=lambda e: -e.seq_no)[: max(1, min(limit, 500))]

    def committed_r2_entries(self, tx_id: str) -> list[WalEntry]:
        if self.fail:
            raise LedgerError()
        return [e for e in self.entries if e.tx_id == tx_id and e.status is WalStatus.COMMITTED]

    def get_entry(self, entry_id: str) -> WalEntry | None:
        return next((e for e in self.entries if e.entry_id == entry_id), None)

    def record_compensation(self, entry_id: str, status: WalStatus) -> WalEntry:
        self.compensated.append((entry_id, status))
        return wal(99)


@dataclass
class FakeSnapshots:
    report: RollbackReport = field(default_factory=lambda: RollbackReport("COMPENSATED", ()))
    seen: list[list[WalEntry]] = field(default_factory=list)

    def verify_and_restore_lifo(self, entries: list[WalEntry]) -> RollbackReport:
        self.seen.append(entries)
        return self.report


@dataclass
class FakeRegistry:
    accepted: list[tuple[str, str, str]] = field(default_factory=list)
    fail: bool = False

    def accept_pin(self, server_id: str, tool_name: str, approver: str) -> str:
        if self.fail:
            raise RegistryError()
        self.accepted.append((server_id, tool_name, approver))
        return f"{server_id}/{tool_name}@v2"


@dataclass
class FakeTaint:
    log: list[tuple[str, ...]] = field(default_factory=list)

    def sessions(self) -> tuple[str, ...]:
        return ("session-1",)

    def sources(self, session_id: str) -> tuple[TaintSource, ...]:
        return (
            TaintSource("src-1", "documents.read_document", Integrity.UNTRUSTED, datetime.now(UTC)),
        )

    def dismiss(self, session_id: str, source_id: str) -> None:
        self.log.append(("dismiss", session_id, source_id))

    def reset_clean_context(self, session_id: str) -> None:
        self.log.append(("reset", session_id))

    def grant(self, session_id: str, grant: DeclassificationGrant) -> None:
        self.log.append(("grant", session_id, grant.scope, grant.target_value))
        self.last_grant = grant


@dataclass
class FakePins:
    drifts_: tuple[PinDrift, ...] = ()

    def drifts(self) -> tuple[PinDrift, ...]:
        return self.drifts_


class FakeDecloaker:
    def __init__(self) -> None:
        self.asked: list[str] = []

    def reveal(self, session_id: str, token: str) -> str | None:
        self.asked.append(token)
        return {"[EMAIL_1]": "jane.doe@example.test", "[SECRET_1]": "hunter2-REAL"}.get(token)


class FakeNotifier:
    def __init__(self) -> None:
        self.notices: list[tuple[str, str]] = []

    def rollback(self, session_id: str, notice: str) -> None:
        self.notices.append((session_id, notice))


def challenge(
    n: int = 1, *, effect: ReversibilityClass = ReversibilityClass.R2, minutes: int = 5
) -> tuple[ApprovalChallenge, HydratedPreview]:
    request = ToolRequest(
        "session-1",
        n,
        "tx-1",
        "documents",
        "write_note",
        "a" * 64,
        "b" * 64,
        effect,
        SinkClass.LOCAL_CLOSED,
        CanonicalPayload({"content": f"note {n}"}),
    )
    digest = request.cloaked_args.sha256
    call = PreparedCall(f"{n:032x}", request, ("vault", 1), digest, PolicyAction.REQUIRE_APPROVAL)
    return (
        ApprovalChallenge(call, datetime.now(UTC) + timedelta(minutes=minutes)),
        HydratedPreview(digest, f"Write note {n}: {XSS}"),
    )


@dataclass
class Rig:
    app: Any
    auth: Authenticator
    deps: ControlRoomDeps
    ledger: FakeLedger
    snapshots: FakeSnapshots
    registry: FakeRegistry
    notifier: FakeNotifier
    decloak: FakeDecloaker
    taint: FakeTaint
    secret_path: Path
    secret: str = ""


def make_rig(tmp_path: Path, **overrides: Any) -> Rig:
    ledger, snapshots, registry = FakeLedger(), FakeSnapshots(), FakeRegistry()
    notifier, decloak, taint = FakeNotifier(), FakeDecloaker(), FakeTaint()
    bus = EventBus()
    deps = ControlRoomDeps(
        cast(LedgerPort, ledger),
        cast(SnapshotPort, snapshots),
        cast(RegistryPort, registry),
        ControlRoomApprovals(bus),
        bus,
        taint=taint,
        pins=FakePins(),
        decloak=decloak,
        notifier=notifier,
    )
    for name, value in overrides.items():
        setattr(deps, name, value)
    auth = Authenticator()
    path = tmp_path / "run" / "controlroom.secret"
    auth.issue_bootstrap_secret(path)
    app = create_app(deps, auth, (HOST,))
    rig = Rig(app, auth, deps, ledger, snapshots, registry, notifier, decloak, taint, path)
    rig.secret = path.read_text(encoding="ascii").strip()
    return rig


@asynccontextmanager
async def client(rig: Rig, *, signed_in: bool = True) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=rig.app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE) as http:
        http.headers["Origin"] = BASE
        if signed_in:
            reply = await http.post("/api/login", json={"secret": rig.secret})
            assert reply.status_code == 200, reply.text
            http.headers["X-CSRF-Token"] = reply.json()["csrf"]
        yield http


# -- bootstrap secret, sessions ---------------------------------------------------------------------


def test_bootstrap_secret_is_owner_only_single_use_and_removed(tmp_path: Path) -> None:
    auth = Authenticator()
    path = tmp_path / "run" / "controlroom.secret"
    auth.issue_bootstrap_secret(path)
    secret = path.read_text(encoding="ascii").strip()
    assert len(secret) >= 40 and secret.isascii()
    if sys.platform != "win32":
        assert (path.stat().st_mode & 0o077) == 0

    assert auth.exchange("wrong") is None
    token, session = auth.exchange(secret) or ("", None)
    assert token and session is not None and token != secret
    assert not path.exists(), "the file is destroyed on first use"
    assert auth.exchange(secret) is None, "single use"
    assert auth.session_for(token) is session and auth.session_for("bogus") is None
    assert auth.session_for(None) is None and auth.session_for("") is None
    assert auth.csrf_valid(session, session.csrf)
    for bad in (None, "", "x" * len(session.csrf)):
        assert not auth.csrf_valid(session, bad)
    assert secret not in repr(session) and token not in repr(session)


def test_lockout_expiry_and_reissue_destroy_stale_secrets(tmp_path: Path) -> None:
    now = [100.0]
    auth = Authenticator(clock=lambda: now[0], max_failures=3, secret_ttl_seconds=60)
    path = tmp_path / "run" / "s"
    auth.issue_bootstrap_secret(path)
    secret = path.read_text(encoding="ascii").strip()
    for _ in range(3):
        assert auth.exchange("nope") is None
    assert not path.exists() and auth.exchange(secret) is None, "lockout burns the secret"

    auth.issue_bootstrap_secret(path)
    first = path.read_text(encoding="ascii").strip()
    auth.issue_bootstrap_secret(path)
    second = path.read_text(encoding="ascii").strip()
    assert first != second and auth.exchange(first) is None
    now[0] += 61
    assert auth.exchange(second) is None and not path.exists(), "expired secrets are destroyed"
    assert auth.exchange(None) is None and auth.exchange(5) is None


def test_session_lifetimes_and_revocation(tmp_path: Path) -> None:
    now = [0.0]
    auth = Authenticator(clock=lambda: now[0], idle_ttl_seconds=100, session_ttl_seconds=500)
    path = tmp_path / "run" / "s"
    for _ in range(3):
        auth.issue_bootstrap_secret(path)
    exchanged = auth.exchange(path.read_text(encoding="ascii").strip())
    assert exchanged is not None
    token = exchanged[0]
    for _ in range(4):  # activity keeps it alive until the absolute limit
        now[0] += 90
        assert auth.session_for(token) is not None
    now[0] += 200
    assert auth.session_for(token) is None, "idle or absolute expiry"

    auth.issue_bootstrap_secret(path)
    token2 = (auth.exchange(path.read_text(encoding="ascii").strip()) or ("", None))[0]
    auth.revoke(token2)
    assert auth.session_for(token2) is None
    auth.revoke(None)
    auth.issue_bootstrap_secret(path)
    auth.revoke_all()
    assert not path.exists()


def test_secret_file_failures_are_reported_and_cleaned(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("x")
    with pytest.raises(GatewayError):
        Authenticator().issue_bootstrap_secret(blocker / "run" / "secret")


# -- request guards: Host, Origin, content type, CSRF -----------------------------------------------


@pytest.mark.asyncio
async def test_login_sets_an_httponly_strict_cookie_and_leaks_nothing(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    async with client(rig, signed_in=False) as http:
        bad = await http.post("/api/login", json={"secret": "wrong"})
        assert bad.status_code == 401 and bad.json() == {"error": "invalid or expired secret"}
        good = await http.post("/api/login", json={"secret": rig.secret})
        assert good.status_code == 200 and set(good.json()) == {"csrf"}
        cookie = good.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=strict" in cookie.replace("Strict", "strict")
        assert rig.secret not in good.text and rig.secret not in cookie
        assert (await http.post("/api/login", json={"secret": rig.secret})).status_code == 401


@pytest.mark.asyncio
async def test_wrong_host_is_refused_on_every_path(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    async with client(rig) as http:
        for host in ("evil.example", "127.0.0.1:9999", "localhost:8765.evil.example", ""):
            for path in ("/", "/app.js", "/api/approvals", "/api/session"):
                reply = await http.get(path, headers={"Host": host})
                assert reply.status_code in (400, 403), (host, path)


@pytest.mark.asyncio
async def test_state_changing_requests_need_same_origin_json_and_csrf(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    async with client(rig) as http:
        csrf = http.headers["X-CSRF-Token"]
        url = "/api/taint/reset"
        body = {"session_id": "session-1"}
        assert (await http.post(url, json=body)).status_code == 200

        for origin in (
            "http://evil.example",
            "http://127.0.0.1:1",
            "null",
            "https://127.0.0.1:8765",
        ):
            assert (await http.post(url, json=body, headers={"Origin": origin})).status_code == 403
        no_origin = http.build_request("POST", url, json=body)
        del no_origin.headers["Origin"]
        assert (await http.send(no_origin)).status_code == 403

        for content_type in (
            "text/plain",
            "application/x-www-form-urlencoded",
            "multipart/form-data",
        ):
            reply = await http.post(
                url, content=b'{"session_id":"s"}', headers={"Content-Type": content_type}
            )
            assert reply.status_code == 415
        assert (
            await http.post(
                url,
                content=b'{"session_id":"s"}',
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
        ).status_code == 200

        assert (
            await http.post(url, json=body, headers={"X-CSRF-Token": "x" * 40})
        ).status_code == 403
        missing = http.build_request("POST", url, json=body)
        del missing.headers["X-CSRF-Token"]
        assert (await http.send(missing)).status_code == 403
        assert (await http.post(url, json=body, headers={"X-CSRF-Token": csrf})).status_code == 200

        assert (
            await http.get("/api/approvals", headers={"Origin": "http://evil.example"})
        ).status_code == 403
        assert (
            await http.get("/api/approvals", headers={"Sec-Fetch-Site": "cross-site"})
        ).status_code == 403
        assert (
            await http.get("/api/approvals", headers={"Sec-Fetch-Site": "same-origin"})
        ).status_code == 200
        for method in ("PUT", "PATCH", "DELETE"):
            reply = await http.request(method, url, headers={"Origin": "http://evil.example"})
            assert reply.status_code == 403


API_ROUTES = [
    ("GET", "/api/session"),
    ("GET", "/api/events"),
    ("GET", "/api/approvals"),
    ("GET", "/api/timeline"),
    ("GET", "/api/taint"),
    ("GET", "/api/pins"),
    ("POST", "/api/logout"),
    ("POST", "/api/approvals/decision"),
    ("POST", "/api/approvals/batch"),
    ("POST", "/api/undo"),
    ("POST", "/api/decloak"),
    ("POST", "/api/taint/dismiss"),
    ("POST", "/api/taint/reset"),
    ("POST", "/api/taint/grant"),
    ("POST", "/api/pins/accept"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize(("method", "path"), API_ROUTES)
async def test_every_api_route_requires_a_session(tmp_path: Path, method: str, path: str) -> None:
    rig = make_rig(tmp_path)
    async with client(rig, signed_in=False) as http:
        reply = await http.request(method, path, json={} if method == "POST" else None)
        assert reply.status_code == 401
        assert reply.json() == {"error": "authentication required"}
        forged = await http.request(
            method,
            path,
            json={} if method == "POST" else None,
            headers={"Cookie": f"{SESSION_COOKIE}=forged"},
        )
        assert forged.status_code == 401


@pytest.mark.asyncio
async def test_logout_ends_the_session(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    async with client(rig) as http:
        assert (await http.get("/api/session")).status_code == 200
        assert (await http.post("/api/logout", json={})).status_code == 200
        assert (await http.get("/api/session")).status_code == 401


@pytest.mark.asyncio
async def test_validation_errors_never_echo_what_was_sent(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    async with client(rig, signed_in=False) as http:
        reply = await http.post("/api/login", json={"secret": ["leaky-value"], "extra": 1})
        assert reply.status_code == 422 and reply.json() == {"error": "invalid request"}
        assert "leaky-value" not in reply.text
    async with client(rig) as http:
        assert (await http.post("/api/undo", json={"tx_id": 7})).status_code == 422


# -- headers and static assets ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_strict_headers_ride_on_every_response_including_errors(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    async with client(rig, signed_in=False) as http:
        replies = [
            await http.get("/"),
            await http.get("/app.js"),
            await http.get("/styles.css"),
            await http.get("/api/approvals"),  # 401
            await http.get("/nope"),  # 404
            await http.get("/", headers={"Host": "evil.example"}),  # 403
            await http.post(
                "/api/login", content=b"x", headers={"Content-Type": "text/plain"}
            ),  # 415
        ]
    assert [r.status_code for r in replies][:3] == [200, 200, 200]
    for reply in replies:
        assert reply.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
        assert reply.headers["x-content-type-options"] == "nosniff"
        assert reply.headers["x-frame-options"] == "DENY"
        assert reply.headers["referrer-policy"] == "no-referrer"
        assert reply.headers["cache-control"] == "no-store"
    assert "default-src 'self'" in CONTENT_SECURITY_POLICY
    assert "script-src 'self'" in CONTENT_SECURITY_POLICY
    assert "unsafe" not in CONTENT_SECURITY_POLICY and "*" not in CONTENT_SECURITY_POLICY
    assert set((await _paths(rig)).split()) == {"404"}, "no interactive API docs"


async def _paths(rig: Rig) -> str:
    async with client(rig, signed_in=False) as http:
        codes = [(await http.get(p)).status_code for p in ("/docs", "/redoc", "/openapi.json")]
        return " ".join(str(code) for code in codes)


@pytest.mark.asyncio
async def test_api_replies_are_json_so_hostile_text_is_inert(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    live, preview = challenge(1)
    task = asyncio.create_task(rig.deps.approvals.await_decision(live, preview, 5))
    await asyncio.sleep(0.05)
    async with client(rig) as http:
        reply = await http.get("/api/approvals")
        assert reply.headers["content-type"].startswith("application/json")
        assert reply.json()["cards"][0]["preview"].endswith(XSS), "hostile text is data, unchanged"
        page = (await http.get("/")).text
    assert XSS not in page and "<script>alert" not in page
    task.cancel()


def test_static_files_have_no_html_injection_sinks() -> None:
    static = Path(api_module.__file__).parent / "static"
    script = (static / "app.js").read_text(encoding="utf-8")
    html = (static / "index.html").read_text(encoding="utf-8")
    sinks = (
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "createContextualFragment",
        "srcdoc",
        "eval(",
        "new Function",
        "javascript:",
        "DOMParser",
    )
    for sink in sinks:
        assert sink not in script, sink
    assert not re.search(r"setAttribute\(\s*['\"]on", script)
    assert not re.search(r"""\.(?:onclick|onerror|onload)\s*=""", script)
    assert not re.search(r"<(?:script|style)[^>]*>[^<]", html), "no inline script or style"
    assert not re.search(r"\son[a-z]+\s*=", html) and 'style="' not in html
    assert re.findall(r'(?:src|href)="([^"]+)"', html) == ["/styles.css", "/app.js"]
    assert "textContent" in script and "createElement" in script


# -- view 1: approval cards ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_decision_is_bound_to_the_card_the_operator_saw(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    live, preview = challenge(1)
    task = asyncio.create_task(rig.deps.approvals.await_decision(live, preview, 5))
    await asyncio.sleep(0.05)
    async with client(rig) as http:
        (card,) = (await http.get("/api/approvals")).json()["cards"]
        assert card["hash"] == live.call.hydrated_payload_hash and card["batchable"] is True
        wrong = await http.post(
            "/api/approvals/decision", json={"id": card["id"], "approved": True, "hash": "0" * 64}
        )
        assert wrong.status_code == 409 and not task.done()
        unknown = await http.post(
            "/api/approvals/decision", json={"id": "f" * 32, "approved": True, "hash": card["hash"]}
        )
        assert unknown.status_code == 409
        ok = await http.post(
            "/api/approvals/decision",
            json={"id": card["id"], "approved": True, "hash": card["hash"]},
        )
        assert ok.status_code == 200
        again = await http.post(
            "/api/approvals/decision",
            json={"id": card["id"], "approved": False, "hash": card["hash"]},
        )
        assert again.status_code == 409, "a decided card cannot be flipped"
    decision = await asyncio.wait_for(task, 2)
    assert decision is not None and decision.approved is True
    assert decision.hydrated_payload_hash == live.call.hydrated_payload_hash
    assert decision.approver == "local_user" and decision.entry_id == live.call.entry_id
    assert live.matches(decision)


@pytest.mark.asyncio
async def test_denial_and_unanswered_waits(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    live, preview = challenge(1)
    approvals = rig.deps.approvals
    assert await approvals.await_decision(live, preview, 0.05) is None
    task = asyncio.create_task(approvals.await_decision(live, preview, 5))
    await asyncio.sleep(0.05)
    assert approvals.decide(live.call.entry_id, False, live.call.hydrated_payload_hash)
    decision = await asyncio.wait_for(task, 2)
    assert decision is not None and decision.approved is False
    assert not approvals.decide(live.call.entry_id, "yes", live.call.hydrated_payload_hash)  # type: ignore[arg-type]
    assert not approvals.decide(live.call.entry_id, True, None)


@pytest.mark.asyncio
async def test_expired_cards_disappear(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    live, preview = challenge(1, minutes=-1)
    await rig.deps.approvals.await_decision(live, preview, 0.01)
    assert rig.deps.approvals.pending() == []
    assert not rig.deps.approvals.decide(live.call.entry_id, True, live.call.hydrated_payload_hash)


@pytest.mark.asyncio
async def test_cards_show_kernel_computed_context_and_survive_a_broken_source(
    tmp_path: Path,
) -> None:
    class Context:
        def context_for(self, c: ApprovalChallenge) -> CardContext:
            return CardContext(
                ("UNKNOWN_DOMAIN", "HOMOGLYPH_WARNING"),
                ("p\u0430ypal.example",),
                ("documents.read_document", "mail.send"),
                "UNTRUSTED_TO_REVERSIBLE_WRITE",
            )

    class Broken:
        def context_for(self, c: ApprovalChallenge) -> CardContext:
            raise RuntimeError

    for source, expected in ((Context(), 2), (Broken(), 0)):
        rig = make_rig(tmp_path / str(expected))
        rig.deps.approvals = ControlRoomApprovals(rig.deps.bus, source)
        live, preview = challenge(1)
        task = asyncio.create_task(rig.deps.approvals.await_decision(live, preview, 5))
        await asyncio.sleep(0.05)
        async with client(rig) as http:
            (card,) = (await http.get("/api/approvals")).json()["cards"]
        assert len(card["flags"]) == expected
        assert card["taint_lineage"] == (
            ["documents.read_document", "mail.send"] if expected else []
        )
        task.cancel()


@pytest.mark.asyncio
async def test_batching_is_all_or_nothing_and_limited_to_untrusted_local_writes(
    tmp_path: Path,
) -> None:
    rig = make_rig(tmp_path)
    approvals = rig.deps.approvals
    r2 = [challenge(n) for n in (1, 2, 3)]
    r4 = challenge(4, effect=ReversibilityClass.R4)
    tasks = [asyncio.create_task(approvals.await_decision(c, p, 5)) for c, p in [*r2, r4]]
    await asyncio.sleep(0.05)
    ids = [c.call.entry_id for c, _ in r2]
    hashes = {c.call.entry_id: c.call.hydrated_payload_hash for c, _ in [*r2, r4]}
    async with client(rig) as http:
        cards = {c["id"]: c for c in (await http.get("/api/approvals")).json()["cards"]}
        assert cards[r4[0].call.entry_id]["batchable"] is False

        def batch(batch_ids: list[str], extra: dict[str, str] | None = None) -> Any:
            return http.post(
                "/api/approvals/batch",
                json={"ids": batch_ids, "approved": True, "hashes": {**hashes, **(extra or {})}},
            )

        assert (await batch([*ids, r4[0].call.entry_id])).status_code == 409, "R4 is never batched"
        assert (await batch([ids[0], ids[0]])).status_code == 409, "duplicate ids"
        assert (await batch([ids[0], "f" * 32])).status_code == 409, "unknown id"
        assert (await batch(ids, {ids[1]: "0" * 64})).status_code == 409, "one stale hash"
        assert all(not t.done() for t in tasks), "a rejected batch decided nothing"

        ok = await batch(ids)
        assert ok.status_code == 200 and ok.json() == {"ok": True, "decided": 3}
    decisions = await asyncio.gather(*tasks[:3])
    assert all(d is not None and d.approved for d in decisions)
    assert not tasks[3].done()
    tasks[3].cancel()


# -- view 2: timeline, verified undo, conflict diff -----------------------------------------------------


@pytest.mark.asyncio
async def test_timeline_lists_metadata_without_arguments_or_results(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.ledger.entries = [
        wal(1),
        wal(2, status=WalStatus.UNCERTAIN),
        wal(3, effect=ReversibilityClass.R0, result="PRIVATE-RESULT"),
    ]
    async with client(rig) as http:
        rows = (await http.get("/api/timeline?limit=2")).json()["entries"]
        assert [r["seq_no"] for r in rows] == [3, 2]
        older = (await http.get("/api/timeline?before=2")).json()["entries"]
        assert [r["seq_no"] for r in older] == [1]
        everything = (await http.get("/api/timeline")).text
        assert "PRIVATE-RESULT" not in everything and "[EMAIL_1]" not in everything
        by_seq = {r["seq_no"]: r for r in rows + older}
        assert by_seq[1]["undoable"] is True and by_seq[2]["undoable"] is False
        assert by_seq[3]["undoable"] is False and by_seq[1]["tool_id"] == "documents.write_note"
        rig.ledger.fail = True
        assert (await http.get("/api/timeline")).status_code == 503


@pytest.mark.asyncio
async def test_operator_undo_records_compensation_and_tells_the_host(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.ledger.entries = [
        wal(1, session="session-a"),
        wal(2, session="session-b", entry_id="b" * 32),
    ]
    rig.snapshots.report = RollbackReport(
        "COMPENSATED", ("b" * 32, f"{1:032x}"), None, "[CLOAKROOM ROLLBACK NOTICE] 2 undone"
    )
    events: list[tuple[str, dict[str, str]]] = []
    with rig.deps.bus.subscribe() as queue:
        async with client(rig) as http:
            reply = await http.post("/api/undo", json={"tx_id": "tx-1"})
        while not queue.empty():
            events.append(queue.get_nowait())
    assert reply.json() == {"status": "COMPENSATED", "restored": 2}
    assert rig.ledger.compensated == [
        ("b" * 32, WalStatus.COMPENSATED),
        (f"{1:032x}", WalStatus.COMPENSATED),
    ]
    assert sorted(s for s, _ in rig.notifier.notices) == ["session-a", "session-b"]
    assert len(rig.snapshots.seen[0]) == 2, "the operator is not limited to one session"
    assert ("timeline", {"tx": "tx-1"}) in events


@pytest.mark.asyncio
async def test_operator_undo_conflict_changes_nothing_and_returns_the_diff(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.ledger.entries = [wal(1)]
    rig.snapshots.report = RollbackReport("CONFLICT_STALE_STATE", (), "- before\n+ after")
    async with client(rig) as http:
        reply = (await http.post("/api/undo", json={"tx_id": "tx-1"})).json()
        assert reply == {"status": "CONFLICT_STALE_STATE", "diff": "- before\n+ after"}
        rig.snapshots.report = RollbackReport("COMPENSATION_FAILED", ("x",))
        failed = (await http.post("/api/undo", json={"tx_id": "tx-1"})).json()
        assert failed == {"status": "COMPENSATION_FAILED", "restored": 1}
        empty = (await http.post("/api/undo", json={"tx_id": "tx-none"})).json()
        assert empty["status"] == "NOTHING_TO_UNDO"
        rig.ledger.fail = True
        assert (await http.post("/api/undo", json={"tx_id": "tx-1"})).status_code == 503
    assert rig.ledger.compensated == [] and rig.notifier.notices == []


# -- view 3: de-cloaked local view -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_local_view_restores_ordinary_handles_but_never_a_secret(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.ledger.entries = [wal(1)]
    async with client(rig) as http:
        reply = (await http.post("/api/decloak", json={"entry_id": f"{1:032x}"})).json()
    assert reply["arguments"]["cloaked"] == '{"to":"[EMAIL_1]"}'
    assert "jane.doe@example.test" in reply["arguments"]["local"]
    local_result = reply["result"]["local"]
    assert "jane.doe@example.test" in local_result
    assert "[SECRET_1]" in local_result and "hunter2" not in json_text(reply), (
        "secrets stay literal"
    )
    assert "[SECRET_1]" not in rig.decloak.asked, "the secret was not even looked up"
    assert reply["revealed"] == 2 and reply["withheld"] == 1


def json_text(value: Any) -> str:
    import json

    return json.dumps(value)


@pytest.mark.asyncio
async def test_local_view_degrades_without_a_restore_hook_or_with_a_failing_one(
    tmp_path: Path,
) -> None:
    rig = make_rig(tmp_path, decloak=None)
    rig.ledger.entries = [wal(1)]
    async with client(rig) as http:
        reply = (await http.post("/api/decloak", json={"entry_id": f"{1:032x}"})).json()
        assert (
            reply["available"] is False and reply["result"]["local"] == reply["result"]["cloaked"]
        )
        assert (await http.post("/api/decloak", json={"entry_id": "f" * 32})).status_code == 404

    class Failing:
        def reveal(self, session_id: str, token: str) -> str | None:
            raise RuntimeError

    broken = make_rig(tmp_path / "b", decloak=Failing())
    broken.ledger.entries = [wal(1)]
    async with client(broken) as http:
        reply = (await http.post("/api/decloak", json={"entry_id": f"{1:032x}"})).json()
    assert reply["revealed"] == 0 and "[EMAIL_1]" in reply["arguments"]["local"]


def test_decloak_text_bounds_the_work_and_does_not_recurse() -> None:
    class Echo:
        def reveal(self, session_id: str, token: str) -> str | None:
            return "[EMAIL_2]"  # a value that looks like a handle is not expanded again

    text, shown, withheld = api_module.decloak_text("[EMAIL_1]" * 300, "s", Echo())
    assert shown == api_module.MAX_REVEALS and withheld == 300 - api_module.MAX_REVEALS
    assert text.count("[EMAIL_2]") == api_module.MAX_REVEALS
    assert api_module.decloak_text("[SECRET_9]", "s", Echo()) == ("[SECRET_9]", 0, 1)
    assert api_module.decloak_text("plain", "s", None) == ("plain", 0, 0)


# -- view 4: clean context, scoped declassification, pins -------------------------------------------------


@pytest.mark.asyncio
async def test_taint_controls_call_the_kernel_hooks_and_bound_grants(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    fixed = datetime(2031, 1, 1, tzinfo=UTC)
    rig.app = create_app(rig.deps, rig.auth, (HOST,), clock=lambda: fixed)
    async with client(rig) as http:
        view = (await http.get("/api/taint")).json()
        assert view["connected"] is True
        (source,) = view["sessions"][0]["sources"]
        assert source["integrity"] == "UNTRUSTED" and source["tool_id"] == "documents.read_document"

        await http.post(
            "/api/taint/dismiss", json={"session_id": "session-1", "source_id": "src-1"}
        )
        await http.post("/api/taint/reset", json={"session_id": "session-1"})
        granted = await http.post(
            "/api/taint/grant",
            json={
                "session_id": "session-1",
                "scope": "destination",
                "target_value": "ok@example.test",
                "ttl_seconds": 600,
            },
        )
        assert len(granted.json()["grant_id"]) == 32
        for bad_ttl in (0, 3601, -5):
            reply = await http.post(
                "/api/taint/grant",
                json={
                    "session_id": "s",
                    "scope": "source",
                    "target_value": "x",
                    "ttl_seconds": bad_ttl,
                },
            )
            assert reply.status_code == 422
        for bad_scope in ("everything", "", None):
            reply = await http.post(
                "/api/taint/grant",
                json={"session_id": "s", "scope": bad_scope, "target_value": "x", "ttl_seconds": 5},
            )
            assert reply.status_code == 422
    assert rig.taint.log == [
        ("dismiss", "session-1", "src-1"),
        ("reset", "session-1"),
        ("grant", "session-1", "destination", "ok@example.test"),
    ]
    grant = rig.taint.last_grant
    assert grant.expires_at == fixed + timedelta(seconds=600) and grant.approved_by == "local_user"


@pytest.mark.asyncio
async def test_taint_controls_report_when_disconnected(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, taint=None, pins=None)
    async with client(rig) as http:
        assert (await http.get("/api/taint")).json() == {"connected": False, "sessions": []}
        assert (await http.get("/api/pins")).json() == {"connected": False, "drifts": []}
        assert (await http.post("/api/taint/reset", json={"session_id": "s"})).status_code == 503
        pin = {"server_id": "documents", "tool_name": "read_document"}
        assert (await http.post("/api/pins/accept", json=pin)).status_code == 409


@pytest.mark.asyncio
async def test_only_low_severity_pin_drift_can_be_accepted(tmp_path: Path) -> None:
    def drift(tool: str, status: PinStatus, diff: str) -> PinDrift:
        return PinDrift(
            "documents",
            tool,
            PinVerificationResult(status, "a" * 64, "b" * 64, diff, ("DESCRIPTION_HASH_CHANGED",)),
        )

    pins = FakePins(
        (
            drift("read_document", PinStatus.LOW_SEVERITY_DRIFT, "- old text\n+ new text"),
            drift("write_note", PinStatus.QUARANTINED_SCHEMA_DRIFT, "- a\n+ b"),
        )
    )
    rig = make_rig(tmp_path, pins=pins)
    async with client(rig) as http:
        listed = {d["tool_name"]: d for d in (await http.get("/api/pins")).json()["drifts"]}
        assert (
            listed["read_document"]["can_accept"] is True
            and listed["write_note"]["can_accept"] is False
        )
        assert listed["read_document"]["diff"] == "- old text\n+ new text"

        quarantined = await http.post(
            "/api/pins/accept", json={"server_id": "documents", "tool_name": "write_note"}
        )
        assert quarantined.status_code == 409
        unknown = await http.post(
            "/api/pins/accept", json={"server_id": "documents", "tool_name": "nope"}
        )
        assert unknown.status_code == 409
        accepted = await http.post(
            "/api/pins/accept", json={"server_id": "documents", "tool_name": "read_document"}
        )
        assert accepted.json() == {"version": "documents/read_document@v2"}
        rig.registry.fail = True
        failed = await http.post(
            "/api/pins/accept", json={"server_id": "documents", "tool_name": "read_document"}
        )
        assert failed.status_code == 409
    assert rig.registry.accepted == [("documents", "read_document", "local_user")]


# -- event bus ------------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_event_bus_is_bounded_and_rejects_unknown_kinds() -> None:
    bus = EventBus(max_queue=2)
    with pytest.raises(ValueError):
        bus.publish("secrets")
    with bus.subscribe() as queue:
        assert bus.subscribers == 1
        for n in range(5):
            bus.publish("approval", id=str(n))
        assert [queue.get_nowait()[1]["id"] for _ in range(2)] == ["3", "4"]
    assert bus.subscribers == 0
    bus.publish("pin")  # nobody listening: harmless


# -- a real loopback server ---------------------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.mark.asyncio
async def test_real_server_streams_events_enforces_hosts_and_logs_no_secrets(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rig = make_rig(tmp_path)
    port = _free_port()
    server = build_control_room(
        rig.deps, secret_path=tmp_path / "run2" / "controlroom.secret", port=port
    )
    secret = (tmp_path / "run2" / "controlroom.secret").read_text(encoding="ascii").strip()
    await server.start()
    try:
        base = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient(base_url=base, headers={"Origin": base}) as http:
            assert (await http.get("/", headers={"Host": "evil.example"})).status_code == 403
            login = await http.post("/api/login", json={"secret": secret})
            assert login.status_code == 200
            csrf = login.json()["csrf"]
            assert not (tmp_path / "run2" / "controlroom.secret").exists()
            token = http.cookies[SESSION_COOKIE]

            async with http.stream("GET", "/api/events", timeout=10) as stream:
                assert stream.headers["content-type"].startswith("text/event-stream")
                assert stream.headers["content-security-policy"] == CONTENT_SECURITY_POLICY
                lines = stream.aiter_lines()
                assert await anext(lines) == ": connected"
                rig.deps.bus.publish("approval", id="abc", state="pending")
                seen: list[str] = []
                while not seen or not seen[-1].startswith("data:"):
                    seen.append(await asyncio.wait_for(anext(lines), 5))
            assert [line for line in seen if line] == [
                "event: approval",
                'data: {"id": "abc", "state": "pending"}',
            ]
            assert (
                await http.post(
                    "/api/taint/reset", json={"session_id": "s"}, headers={"X-CSRF-Token": csrf}
                )
            ).status_code == 200
    finally:
        await server.stop()
    # Server-side loggers only: httpx/httpcore are this test's own client and log its cookies.
    logged = " ".join(
        record.getMessage()
        for record in caplog.records
        if not record.name.startswith(("httpx", "httpcore"))
    )
    for secret_value in (secret, token, csrf):
        assert secret_value not in logged, "no credential ever reaches a log"
    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)


def test_the_server_refuses_non_loopback_hosts_and_bad_ports(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    for host, port in (
        ("0.0.0.0", 8765),
        ("192.168.1.5", 8765),
        ("localhost", 8765),
        ("127.0.0.1", 0),
        ("127.0.0.1", 70000),
    ):
        with pytest.raises(GatewayError):
            build_control_room(rig.deps, secret_path=tmp_path / "x" / "s", host=host, port=port)
    assert not (tmp_path / "x" / "s").exists(), "a refused server never wrote a secret"
