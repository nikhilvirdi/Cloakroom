"""Observability: every metric comes from real requests, and nothing is counted by hand."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_controlroom import client, make_rig

from cloakroom.controlroom.observability import MetricsRecorder


def test_recorder_summarises_only_what_it_was_given() -> None:
    now = [10_000.0]
    recorder = MetricsRecorder(clock=lambda: now[0])
    empty = recorder.snapshot()
    assert empty["requests_per_minute"] == 0 and empty["total_requests"] == 0
    assert empty["error_rate_percent"] == 0.0 and empty["p95_latency_ms"] == 0.0

    for ms in (10.0, 20.0, 30.0, 40.0):
        recorder.record("GET", "/api/timeline", 200, ms, "a|ua")
    recorder.record("POST", "/api/undo", 500, 100.0, "b|ua")

    snap = recorder.snapshot()
    assert snap["requests_per_minute"] == 5 and snap["total_requests"] == 5
    assert snap["failed_requests"] == 1 and snap["server_errors"] == 1
    assert snap["error_rate_percent"] == 20.0
    assert snap["avg_latency_ms"] == 40.0 and snap["p95_latency_ms"] == 100.0
    assert snap["active_devices"] == 2
    assert snap["recent"][0]["path"] == "/api/undo" and snap["series"][-1]["requests"] == 5

    now[0] += 120  # two minutes later nothing is "per minute" any more, the total remains
    later = recorder.snapshot()
    assert later["requests_per_minute"] == 0 and later["total_requests"] == 5
    assert later["failed_requests"] == 1, "still inside the 5-minute window"
    now[0] += 400
    assert (
        recorder.snapshot()["failed_requests"] == 0 and recorder.snapshot()["active_devices"] == 0
    )


@pytest.mark.asyncio
async def test_real_requests_show_up_in_metrics_and_the_dashboard_does_not_count_itself(
    tmp_path: Path,
) -> None:
    rig = make_rig(tmp_path)
    async with client(rig) as http:
        before = (await http.get("/api/metrics")).json()
        assert before["total_requests"] == 1, "only the login so far"

        assert (await http.get("/api/timeline")).status_code == 200
        assert (await http.get("/api/approvals")).status_code == 200
        assert (await http.get("/api/does-not-exist")).status_code == 404
        assert (await http.get("/observability")).status_code == 200  # the page is not counted

        snap = (await http.get("/api/metrics")).json()
        assert snap["total_requests"] == 4
        assert snap["failed_requests"] == 1
        assert snap["error_rate_percent"] == 25.0
        assert snap["requests_per_minute"] == 4
        assert snap["active_devices"] == 1
        assert snap["avg_latency_ms"] > 0 and snap["p95_latency_ms"] >= snap["avg_latency_ms"] / 4
        paths = [r["path"] for r in snap["recent"]]
        assert paths[:3] == ["/api/does-not-exist", "/api/approvals", "/api/timeline"]
        assert "/api/metrics" not in paths and "/observability" not in paths


@pytest.mark.asyncio
async def test_refused_and_unauthenticated_requests_are_counted_as_failures(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    async with client(rig, signed_in=False) as http:
        assert (await http.get("/api/timeline")).status_code == 401
        wrong_host = await http.get("/api/timeline", headers={"Host": "evil.example:8765"})
        assert wrong_host.status_code == 403
    assert rig.app.state.metrics.snapshot()["failed_requests"] == 2


@pytest.mark.asyncio
async def test_metrics_need_a_session_but_the_page_shell_carries_no_data(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    async with client(rig, signed_in=False) as http:
        assert (await http.get("/api/metrics")).status_code == 401
        for path in ("/observability", "/observability.js", "/observability.css"):
            reply = await http.get(path)
            assert reply.status_code == 200
            assert "script-src 'self'" in reply.headers["content-security-policy"]
        page = (await http.get("/observability")).text
        assert "<script>" not in page, "the script is served as a file, as the CSP requires"
