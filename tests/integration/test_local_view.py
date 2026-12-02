"""The operator's local view: a handle in a ledger entry can be shown as its real value, locally.

Runs on the real composed runtime (the same wiring ``cloak daemon`` uses), so it fails if the
daemon ever stops handing the Control Room a reveal provider.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from harness.isolation import isolated_profile
from test_gate3_medical_bill_e2e import _handle, rig

from cloakroom.pipeline.hooks import PipelineDecloaker


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with isolated_profile(tmp_path, monkeypatch) as root:
        yield root


@pytest.mark.asyncio
async def test_the_running_daemon_restores_handles_for_the_operator_only(profile: Path) -> None:
    async with rig(profile) as r:
        bill = await r.call("documents.read_document", {"path": "hospital_bill.txt"})
        account = _handle(bill, "ACCT")
        assert "50100234567890" not in json.dumps(bill), "the assistant only ever sees handles"

        entries = (await r.operator.get("/api/timeline")).json()["entries"]
        read = next(e for e in entries if e["tool_id"] == "documents.read_document")
        view = (await r.post("/api/decloak", {"entry_id": read["entry_id"]})).json()

        assert view["available"] is True, "the daemon wires a reveal provider"
        assert account in view["result"]["cloaked"]
        assert "50100234567890" not in view["result"]["cloaked"]
        assert "50100234567890" in view["result"]["local"]
        assert account not in view["result"]["local"]
        assert view["revealed"] >= 1

        assert r.runtime.composed is not None
        decloaker = PipelineDecloaker(r.runtime.composed.vault)
        session = read["session_id"]
        assert decloaker.reveal(session, account) == "50100234567890"
        assert decloaker.reveal("another-session", account) is None, "only the owning session"
        for refused in ("[SECRET_1]", "[ACCT_999999]", "ACCT_1", "[ACCT_1] [ACCT_2]", "", "{}"):
            assert decloaker.reveal(session, refused) is None, refused
