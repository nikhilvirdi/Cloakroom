"""Live observability for the Control Room: traffic, errors, latency, and active devices.

Every number comes from real requests: ``MetricsMiddleware`` times each HTTP request the app
serves and hands it to a ``MetricsRecorder``, and ``GET /api/metrics`` summarises what was
recorded. Nothing is seeded, simulated, or typed in. State is in memory and starts empty.

For the frontend: poll ``GET /api/metrics`` every second or two (signed-in session required) and
render the fields below. ``/observability`` is a small stand-in page that does exactly that, so
the new frontend can replace it without touching anything else.

``GET /api/metrics`` returns::

    {
      "requests_per_minute": int,     # requests finished in the last 60 s
      "total_requests": int,          # since the server started
      "failed_requests": int,         # status >= 400 (or an unhandled error), last 5 min
      "server_errors": int,           # of those, status >= 500
      "error_rate_percent": float,    # failed / requests, last 5 min
      "avg_latency_ms": float,        # last 5 min
      "p95_latency_ms": float,        # last 5 min, nearest rank
      "active_devices": int,          # distinct (client address, user agent), last 5 min
      "window_seconds": 300,
      "uptime_seconds": int,
      "series": [{"minute": "HH:MM", "requests": int, "errors": int}, ...],  # last 10 min
      "recent": [{"time": "HH:MM:SS", "method": str, "path": str, "status": int, "ms": float}]
    }

The dashboard's own polling (``/api/metrics``, ``/observability*``) and the long-lived event
stream (``/api/events``) are not counted, so the numbers describe the application, not the page.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import Lock
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.responses import Response
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

WINDOW_SECONDS = 300
SERIES_MINUTES = 10
RECENT_LIMIT = 15
MAX_KEPT = 20_000
UNCOUNTED_PATHS = frozenset(
    {"/api/metrics", "/api/events", "/observability", "/observability.js", "/observability.css"}
)


@dataclass(frozen=True, slots=True)
class _Sample:
    at: float  # epoch seconds
    method: str
    path: str
    status: int
    ms: float
    device: str


class MetricsRecorder:
    """Keep recent request samples and summarise them."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._started = clock()
        self._samples: deque[_Sample] = deque(maxlen=MAX_KEPT)
        self._total = 0
        self._lock = Lock()

    def record(self, method: str, path: str, status: int, ms: float, device: str) -> None:
        with self._lock:
            self._total += 1
            self._samples.append(_Sample(self._clock(), method, path, status, ms, device))

    def snapshot(self) -> dict[str, Any]:
        now = self._clock()
        with self._lock:
            samples = list(self._samples)
            total = self._total
        recent_window = [s for s in samples if now - s.at <= WINDOW_SECONDS]
        failed = [s for s in recent_window if s.status >= 400]
        latencies = sorted(s.ms for s in recent_window)
        p95 = latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else 0.0
        series = []
        for ago in range(SERIES_MINUTES - 1, -1, -1):
            start = (int(now // 60) - ago) * 60
            bucket = [s for s in samples if start <= s.at < start + 60]
            series.append(
                {
                    "minute": datetime.fromtimestamp(start, UTC).strftime("%H:%M"),
                    "requests": len(bucket),
                    "errors": sum(1 for s in bucket if s.status >= 400),
                }
            )
        return {
            "requests_per_minute": sum(1 for s in recent_window if now - s.at <= 60),
            "total_requests": total,
            "failed_requests": len(failed),
            "server_errors": sum(1 for s in failed if s.status >= 500),
            "error_rate_percent": round(100 * len(failed) / len(recent_window), 1)
            if recent_window
            else 0.0,
            "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0.0,
            "p95_latency_ms": round(p95, 1),
            "active_devices": len({s.device for s in recent_window}),
            "window_seconds": WINDOW_SECONDS,
            "uptime_seconds": int(now - self._started),
            "series": series,
            "recent": [
                {
                    "time": datetime.fromtimestamp(s.at, UTC).strftime("%H:%M:%S"),
                    "method": s.method,
                    "path": s.path,
                    "status": s.status,
                    "ms": round(s.ms, 1),
                }
                for s in reversed(samples[-RECENT_LIMIT:])
            ],
        }


class MetricsMiddleware:
    """Time every HTTP request and record its status. Outermost, so refusals are counted too."""

    def __init__(self, app: ASGIApp, recorder: MetricsRecorder) -> None:
        self._app = app
        self._recorder = recorder

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in UNCOUNTED_PATHS:
            await self._app(scope, receive, send)
            return
        started = time.perf_counter()
        status = 500  # stays 500 if the app raises before it answers
        headers = Headers(scope=scope)
        client = scope.get("client") or ("unknown", 0)
        device = f"{client[0]}|{headers.get('user-agent', '')[:120]}"

        async def observing(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self._app(scope, receive, observing)
        finally:
            self._recorder.record(
                scope["method"],
                scope["path"],
                status,
                (time.perf_counter() - started) * 1000,
                device,
            )


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>Cloakroom observability</title>
<link rel="stylesheet" href="/observability.css"></head>
<body><h1>Cloakroom observability</h1>
<p id="status">Connecting...</p>
<div class="cards">
  <div><span>Requests / min</span><b id="rpm">-</b></div>
  <div><span>Failed requests</span><b id="failed">-</b></div>
  <div><span>Error rate</span><b id="rate">-</b></div>
  <div><span>Avg latency</span><b id="avg">-</b></div>
  <div><span>P95 latency</span><b id="p95">-</b></div>
  <div><span>Active devices</span><b id="devices">-</b></div>
</div>
<h2>Requests per minute (last 10 minutes)</h2>
<table id="series"></table>
<h2>Latest requests</h2>
<table id="recent"></table>
<script src="/observability.js"></script></body></html>
"""

_CSS = """body{font:14px system-ui,sans-serif;margin:24px;max-width:900px}
.cards{display:flex;flex-wrap:wrap;gap:12px}
.cards div{border:1px solid #bbb;border-radius:6px;padding:10px 14px;min-width:120px}
.cards span{display:block;color:#555}.cards b{font-size:24px}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ddd;padding:3px 8px;text-align:left}
.bad{color:#b00020}
"""

_JS = """const text = (id, value) => { document.getElementById(id).textContent = value; };
const row = (cells) => {
  const tr = document.createElement('tr');
  for (const [value, bad] of cells) {
    const td = document.createElement('td');
    td.textContent = value;
    if (bad) td.className = 'bad';
    tr.appendChild(td);
  }
  return tr;
};
async function refresh() {
  try {
    const reply = await fetch('/api/metrics', { credentials: 'same-origin' });
    if (reply.status === 401) { text('status', 'Sign in on the Control Room first, then reload.'); return; }
    const m = await reply.json();
    text('status', 'Live. Updated ' + new Date().toLocaleTimeString() + ', up ' + m.uptime_seconds + ' s.');
    text('rpm', m.requests_per_minute);
    text('failed', m.failed_requests + ' (' + m.server_errors + ' server)');
    text('rate', m.error_rate_percent + ' %');
    text('avg', m.avg_latency_ms + ' ms');
    text('p95', m.p95_latency_ms + ' ms');
    text('devices', m.active_devices);
    document.getElementById('series').replaceChildren(
      row([['UTC minute'], ['Requests'], ['Errors']]),
      ...m.series.map((s) => row([[s.minute], [s.requests], [s.errors, s.errors > 0]])));
    document.getElementById('recent').replaceChildren(
      row([['Time'], ['Method'], ['Path'], ['Status'], ['ms']]),
      ...m.recent.map((r) => row([[r.time], [r.method], [r.path], [r.status, r.status >= 400], [r.ms]])));
  } catch (error) {
    text('status', 'Cannot reach the server.');
  }
}
refresh();
setInterval(refresh, 2000);
"""


def register_observability(
    app: FastAPI, recorder: MetricsRecorder, session_guard: Callable[..., Any]
) -> None:
    """Add the middleware, ``GET /api/metrics`` (session required) and the stand-in page."""
    app.add_middleware(MetricsMiddleware, recorder=recorder)
    app.state.metrics = recorder

    guard = Depends(session_guard)

    async def metrics(_: Any = guard) -> dict[str, Any]:
        return recorder.snapshot()

    app.add_api_route("/api/metrics", metrics, methods=["GET"])

    def serve(body: str, media: str) -> Callable[[], Response]:
        return lambda: Response(body, media_type=media)

    for path, body, media in (
        ("/observability", _PAGE, "text/html; charset=utf-8"),
        ("/observability.js", _JS, "text/javascript; charset=utf-8"),
        ("/observability.css", _CSS, "text/css; charset=utf-8"),
    ):
        app.add_api_route(path, serve(body, media), methods=["GET"], include_in_schema=False)
