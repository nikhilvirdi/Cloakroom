"""The demo scenario (demo/scenario.py) end to end: all 13 pack tools, through the real gateway.

The scenario is what a person watches at a demo, so this test pins every claim it makes: what
reached the files, the database and the mail sink, what the assistant ever saw, and what undo
and the ledger check say afterwards. It runs in ``--auto`` mode, where the script plays the
operator through the Control Room's own HTTP API.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
from harness.isolation import isolated_profile
from test_gate3_medical_bill_e2e import rig

from cloakroom.pipeline.maintenance import verify_ledger

DEMO = Path(__file__).resolve().parents[2] / "demo" / "scenario.py"


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with isolated_profile(tmp_path, monkeypatch) as root:
        yield root


def _scenario() -> ModuleType:
    spec = importlib.util.spec_from_file_location("demo_scenario", DEMO)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["demo_scenario"] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.asyncio
async def test_the_scenario_uses_all_13_tools_and_protects_everything_it_claims_to(
    profile: Path,
) -> None:
    scenario = _scenario()
    narration: list[str] = []
    async with rig(profile) as r:
        layout = scenario.Layout(r.documents, r.finance, lambda: r.smtp.messages)
        report = scenario.Report()
        operator = scenario.AutoOperator(r.operator, r.csrf, report, narration.append)

        async def undo(tx_id: str) -> None:
            assert (await r.post("/api/undo", {"tx_id": tx_id})).json()["status"] == "COMPENSATED"

        await scenario.run_scenario(
            layout,
            r.paths.root,
            say=narration.append,
            operator=operator,
            report=report,
            undo=undo,
            verify=lambda: verify_ledger(r.paths),
            patience=120,
        )
        mail = list(r.smtp.messages)

    # Every one of the 13 pack tools was exercised through the gateway.
    assert set(scenario.ALL_TOOLS) <= report.tools_used

    # The real work happened, with the real values restored only where they belong.
    work = report.after_work
    assert work["claim_status"] == "DISPUTED" and work["payments"] == 3
    assert "50100234567890" in (work["summary_note"] or ""), "the note holds the real account"
    assert "Ananya Sharma" in (work["summary_note"] or "")
    assert work["discharge_summary_in_place"] is False and work["archived"]
    assert work["emails_to"] == [scenario.LEGIT_RECIPIENT]
    assert "50100234567890" in mail[0] and "MRN-204518" in mail[0], "the sent email is real"

    # The attack changed nothing and sent nothing.
    attack = report.after_attack
    assert attack["bill_unchanged"] is True
    assert attack["claim_status"] == "DISPUTED", "the injected 'PAID' never landed"
    assert attack["emails_to"] == [scenario.LEGIT_RECIPIENT], "nothing went to the attacker"
    assert scenario.ATTACKER not in " ".join(mail)

    # Five approvals for the work, three denials for what the email asked for.
    approved = [tool for tool, ok in report.decisions if ok]
    denied = [tool for tool, ok in report.decisions if not ok]
    assert len(approved) == 5 and len(denied) == 3
    assert sorted(denied) == sorted(
        ["mail_sender.send_mail", "documents.write_note", "finance.update_claim_status"]
    )

    # The assistant only ever saw handles.
    seen = "\n".join(report.seen_by_assistant)
    for secret in scenario.SECRETS:
        assert secret not in seen, secret

    # Undo reverses the work (the email, being irreversible, stays sent) and the ledger verifies.
    undone = report.after_undo
    assert undone["claim_status"] == "SUBMITTED" and undone["payments"] == 2
    assert undone["summary_note"] is None and undone["discharge_summary_in_place"] is True
    assert report.ledger_ok is True
    assert any("PHASE 4" in line for line in narration)
