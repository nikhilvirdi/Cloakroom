"""Tests for Milestone 3: cross-language repo profiler and Cloakroom self-exclusion."""

from __future__ import annotations

from pathlib import Path

from tools.whackiest.repo_profiler import profile_repository

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parents[2]


def test_profiles_four_synthetic_categories() -> None:
    ai_ml = profile_repository(FIXTURES_DIR / "ai_ml")
    assert ai_ml.primary_category == "ai_ml"
    assert "torch" in ai_ml.tech_stack
    assert "crop disease" in ai_ml.problem_statement.lower()

    fintech = profile_repository(FIXTURES_DIR / "fintech")
    assert fintech.primary_category == "fintech"
    assert fintech.repo_name == "splitledger"
    assert "escrow" in fintech.problem_statement.lower()

    web_app = profile_repository(FIXTURES_DIR / "web_app")
    assert web_app.primary_category == "web_app"
    assert "react" in web_app.tech_stack
    assert "npm run dev" in web_app.verified_commands

    dev_tool = profile_repository(FIXTURES_DIR / "dev_tool")
    assert dev_tool.primary_category == "dev_tool"
    assert "envguard" in dev_tool.verified_commands
    assert "src/envguard/cli.py" in dev_tool.entry_points


def test_cloakroom_self_exclusion_and_asset_discovery() -> None:
    profile = profile_repository(REPO_ROOT)
    assert profile.repo_name == "cloakroom"
    assert all(not p.startswith("tools/whackiest") for p in profile.tree_summary)
    assert all(not p.startswith("tests/whackiest") for p in profile.tree_summary)
    assert all(not p.startswith("tools/whackiest") for p in profile.key_modules)
    assert "Brownie1.pdf" not in profile.tree_summary
    assert any(d.endswith(".svg") for d in profile.diagrams)
    assert "cloakroom" in profile.verified_commands
