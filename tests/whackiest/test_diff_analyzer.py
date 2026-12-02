"""Tests for Milestone 1: config, LLM client provider chain, and diff analyzer."""

from __future__ import annotations

import io
import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from tools.whackiest.config import PREFIXES, WhackiestConfig
from tools.whackiest.diff_analyzer import (
    analyze_diff_entries,
    analyze_staged_diff,
    redact_secrets,
)
from tools.whackiest.llm_client import LLMClient, extract_json_object


class _FakeHTTPResponse:
    def __init__(self, payload: dict[str, Any], status: int = 200) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def test_prefixes_and_config_loading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(PREFIXES) == 9
    cfg_file = tmp_path / ".whackiest.json"
    cfg_file.write_text(
        json.dumps({"ollama_model": "qwen2.5-coder:14b", "hook_timeout_sec": 30}),
        encoding="utf-8",
    )
    monkeypatch.setenv("WHACKIEST_PROVIDER", "ollama")
    monkeypatch.setenv("WHACKIEST_OLLAMA_MODEL", "qwen2.5-coder:7b")

    cfg = WhackiestConfig.load(tmp_path)
    assert cfg.provider == "ollama"
    assert cfg.ollama_model == "qwen2.5-coder:7b"
    assert cfg.hook_timeout_sec == 30
    assert "tools/whackiest" in cfg.exclude_profile_paths


def test_extract_json_object_handles_fences_and_prose() -> None:
    assert extract_json_object('```json\n{"prefix": "whack", "description": "add auth"}\n```') == {
        "prefix": "whack",
        "description": "add auth",
    }
    assert extract_json_object('Here is the result: {"a": 1, "b": {"c": "}"}} done.') == {
        "a": 1,
        "b": {"c": "}"},
    }
    assert extract_json_object("not json at all") is None


def test_llm_client_provider_priority_and_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("WHACKIEST_PROVIDER", "auto")

    client = LLMClient(WhackiestConfig(provider="auto"))

    def fake_urlopen(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        url = req.full_url
        if url.endswith("/api/tags"):
            return _FakeHTTPResponse({"models": [{"name": "qwen2.5-coder:7b"}]})
        if url.endswith("/api/chat"):
            return _FakeHTTPResponse(
                {"message": {"content": '{"prefix": "unbreak", "description": "fix null guard"}'}}
            )
        raise AssertionError(f"Unexpected URL: {url}")

    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        result = client.complete_json("sys", "user", timeout=25)

    assert result == {"prefix": "unbreak", "description": "fix null guard"}
    assert client.last_provider == "ollama/qwen2.5-coder:7b"

    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")
    assert client.resolve_provider() == "gemini"

    with patch(
        "urllib.request.urlopen",
        return_value=_FakeHTTPResponse(
            {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}
        ),
    ):
        gem = client.complete_json("sys", "user", timeout=25)
    assert gem == {"ok": True}
    assert client.last_provider.startswith("gemini/")

    with patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
        assert client.complete_json("sys", "user", timeout=5) is None
        assert client.last_provider == "heuristic"


@pytest.mark.parametrize(
    ("entries", "expected_prefix"),
    [
        (
            [
                (
                    "src/api/client.py",
                    "M",
                    8,
                    2,
                    False,
                    None,
                    "+if payload is None:\n+    raise ValueError('timeout fix')\n",
                )
            ],
            "unbreak",
        ),
        (
            [
                (
                    "src/auth/google_oauth.py",
                    "A",
                    45,
                    0,
                    False,
                    None,
                    "+def register_google_oauth_route():\n+    return 'ok'\n",
                )
            ],
            "whack",
        ),
        (
            [
                (
                    "docs/INSTALL.md",
                    "M",
                    12,
                    4,
                    False,
                    None,
                    "+Run uv sync to install dependencies.\n",
                )
            ],
            "scribble",
        ),
        (
            [
                (
                    "tests/unit/test_auth.py",
                    "A",
                    30,
                    0,
                    False,
                    None,
                    "+def test_login_succeeds():\n+    assert True\n",
                )
            ],
            "checkpoint",
        ),
        (
            [
                (
                    "frontend/src/components/Dashboard.css",
                    "M",
                    14,
                    6,
                    False,
                    None,
                    "+.dashboard-grid { padding: 1rem; gap: 1rem; }\n",
                )
            ],
            "polish",
        ),
        (
            [
                (
                    "src/ml/predictor.py",
                    "M",
                    25,
                    5,
                    False,
                    None,
                    "+import torch\n+embeddings = model.eval()(tokens)\n",
                )
            ],
            "brainwave",
        ),
        (
            [
                (
                    "experiments/rag_eval.ipynb",
                    "A",
                    60,
                    0,
                    False,
                    None,
                    "+{'cells': []}\n",
                )
            ],
            "experiment",
        ),
        (
            [
                (
                    "src/core/ports.py",
                    "R",
                    4,
                    4,
                    False,
                    "src/core/interfaces.py",
                    "+# refactor interface port\n",
                )
            ],
            "blueprint",
        ),
        (
            [
                (
                    "src/cache/lookup.py",
                    "M",
                    15,
                    9,
                    False,
                    None,
                    "+@lru_cache(maxsize=1024)\n+async def batch_fetch():\n+    pass\n",
                )
            ],
            "tune",
        ),
    ],
)
def test_single_category_classification(
    entries: list[tuple[str, str, int, int, bool, str | None, str]],
    expected_prefix: str,
) -> None:
    analysis = analyze_diff_entries(entries)
    assert analysis.has_changes is True
    assert analysis.ranked_prefixes[0][0] == expected_prefix


def test_lockfile_binary_and_secret_redaction() -> None:
    raw = (
        "+OPENAI_KEY = 'sk-proj-abcdefghijklmnopqrstuvwxyz123456'\n"
        "+GITHUB_TOKEN = 'ghp_1234567890abcdefghijklmnopqr'\n"
    )
    redacted, hits = redact_secrets(raw)
    assert hits >= 2
    assert "sk-proj-" not in redacted
    assert "ghp_" not in redacted
    assert "[REDACTED]" in redacted

    analysis = analyze_diff_entries(
        [
            ("uv.lock", "M", 500, 120, False, None, "+huge lockfile diff" * 100),
            ("assets/diagram.png", "A", 0, 0, True, None, ""),
            (".env", "A", 3, 0, False, None, "+SECRET_KEY=supersecretvalue123\n"),
            ("src/app.py", "M", 4, 1, False, None, raw),
        ]
    )
    assert "lockfile updated: uv.lock (+500/-120)" in analysis.digest
    assert "binary changed: assets/diagram.png [A]" in analysis.digest
    assert "secret-bearing file redacted: .env [A]" in analysis.digest
    assert "supersecretvalue123" not in analysis.digest
    assert "sk-proj-" not in analysis.digest
    assert analysis.redacted_count >= 2


def test_multi_category_detection_and_feature_plus_tests() -> None:
    # UI + ML -> multi_category=True
    mixed = analyze_diff_entries(
        [
            (
                "frontend/src/components/Chart.tsx",
                "M",
                12,
                3,
                False,
                None,
                "+<div className='flexbox padding'>Layout</div>\n",
            ),
            (
                "src/ml/inference.py",
                "M",
                18,
                2,
                False,
                None,
                "+import torch\n+def predict(x): return model.eval()(x)\n",
            ),
        ]
    )
    assert mixed.multi_category is True
    assert set(mixed.categories_detected) >= {"polish", "brainwave"}

    # Feature + accompanying unit tests -> primary is whack, not treated as confusing split
    feature_and_tests = analyze_diff_entries(
        [
            (
                "src/auth/sso.py",
                "A",
                40,
                0,
                False,
                None,
                "+def add_sso_login():\n+    return True\n",
            ),
            (
                "tests/unit/test_sso.py",
                "A",
                20,
                0,
                False,
                None,
                "+def test_sso_login():\n+    assert True\n",
            ),
        ]
    )
    assert feature_and_tests.ranked_prefixes[0][0] == "whack"
    assert feature_and_tests.multi_category is False


def test_analyze_staged_diff_in_real_git_repo(tmp_path: Path) -> None:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test User"],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )

    assert analyze_staged_diff(tmp_path).has_changes is False

    (tmp_path / "app.py").write_text("def greet():\n    return 'hi'\n", encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")
    subprocess.run(["git", "add", "app.py", "package-lock.json"], cwd=tmp_path, check=True)

    analysis = analyze_staged_diff(tmp_path)
    assert analysis.has_changes is True
    assert "lockfile updated: package-lock.json" in analysis.digest
    assert analysis.ranked_prefixes[0][0] == "whack"

    # Unstaged edits should not appear in staged analysis.
    (tmp_path / "unstaged.md").write_text("# Unstaged doc\n", encoding="utf-8")
    analysis2 = analyze_staged_diff(tmp_path)
    assert all(f.path != "unstaged.md" for f in analysis2.files)
    # Keep io referenced cleanly for ruff if unused otherwise.
    _ = io.StringIO()
# demo test comment
# demo test comment
