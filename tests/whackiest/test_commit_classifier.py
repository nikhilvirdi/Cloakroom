"""Tests for Milestone 2: commit classifier, /dev/tty UI, and hook installer."""

from __future__ import annotations

import io
import json
import os
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from tools.whackiest.commit_classifier import (
    classify_diff,
    handle_prepare_commit_msg,
    sanitize_description,
)
from tools.whackiest.config import WhackiestConfig
from tools.whackiest.diff_analyzer import analyze_diff_entries
from tools.whackiest.install_hooks import BACKUP_SUFFIX, install_hook, uninstall_hook
from tools.whackiest.llm_client import LLMClient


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


def _init_git_repo(path: Path) -> None:
    subprocess.run(["git", "init"], cwd=path, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "dev@example.com"],
        cwd=path,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Dev User"],
        cwd=path,
        check=True,
        capture_output=True,
    )


def test_sanitize_description_rules() -> None:
    assert sanitize_description("whack: Add Google Login.\n", prefix="whack") == "add Google Login"
    assert sanitize_description("API timeout fix", prefix="unbreak") == "API timeout fix"
    long_text = "implement " + "very " * 20 + "long feature description"
    cleaned = sanitize_description(long_text, prefix="whack")
    assert len(cleaned) <= 72


def test_classify_diff_with_mocked_ollama_gemini_and_heuristic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = analyze_diff_entries(
        [
            (
                "src/ml/ranker.py",
                "A",
                35,
                0,
                False,
                None,
                "+import torch\n+def predict_scores(x): return x\n",
            )
        ]
    )

    # 1. Mocked Ollama qwen2.5-coder:7b
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    cfg_ollama = WhackiestConfig(provider="ollama")

    def fake_ollama(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        if req.full_url.endswith("/api/tags"):
            return _FakeHTTPResponse({"models": [{"name": "qwen2.5-coder:7b"}]})
        return _FakeHTTPResponse(
            {
                "message": {
                    "content": json.dumps(
                        {
                            "primary": {
                                "prefix": "brainwave",
                                "description": "Brainwave: Add PyTorch score ranker.",
                                "confidence": 0.92,
                                "reason": "Adds ML inference module.",
                            },
                            "alternatives": [
                                {
                                    "prefix": "whack",
                                    "description": "add ranker module",
                                    "reason": "New file added.",
                                }
                            ],
                            "multi_category": False,
                            "split_suggestion": "",
                        }
                    )
                }
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_ollama):
        res_ollama = classify_diff(analysis, config=cfg_ollama)
    assert res_ollama.provider == "ollama/qwen2.5-coder:7b"
    assert res_ollama.primary.format_message() == "brainwave: add PyTorch score ranker"
    assert res_ollama.alternatives[0].prefix == "whack"

    # 2. Mocked Gemini
    monkeypatch.setenv("GEMINI_API_KEY", "test-gem")
    cfg_gemini = WhackiestConfig(provider="gemini")
    with patch(
        "urllib.request.urlopen",
        return_value=_FakeHTTPResponse(
            {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": json.dumps(
                                        {
                                            "primary": {
                                                "prefix": "brainwave",
                                                "description": "implement neural ranker",
                                                "confidence": 0.95,
                                                "reason": "ML ranker.",
                                            },
                                            "alternatives": [],
                                            "multi_category": False,
                                            "split_suggestion": "",
                                        }
                                    )
                                }
                            ]
                        }
                    }
                ]
            }
        ),
    ):
        res_gem = classify_diff(analysis, config=cfg_gemini)
    assert res_gem.provider == "gemini/gemini-2.5-flash"
    assert res_gem.primary.format_message() == "brainwave: implement neural ranker"

    # 3. Heuristic fallback
    res_heur = classify_diff(analysis, config=WhackiestConfig(provider="heuristic"))
    assert res_heur.provider == "heuristic"
    assert res_heur.primary.prefix == "brainwave"


def test_interactive_actions_switch_edit_regenerate_and_abort(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "ui.css").write_text(".btn { padding: 8px; }\n", encoding="utf-8")
    (tmp_path / "ml.py").write_text("import torch\ndef infer(): return 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "ui.css", "ml.py"], cwd=tmp_path, check=True)

    cfg = WhackiestConfig(provider="heuristic")
    msg_file = tmp_path / "COMMIT_EDITMSG"

    # Switch to alternative 1
    msg_file.write_text("# comment line\n", encoding="utf-8")
    out_switch = io.StringIO()
    rc = handle_prepare_commit_msg(
        msg_file,
        repo_root=tmp_path,
        config=cfg,
        tty_streams=(io.StringIO("1\n"), out_switch),
    )
    assert rc == 0
    assert "Alternatives:" in out_switch.getvalue()
    first_line = msg_file.read_text(encoding="utf-8").splitlines()[0]
    assert first_line.startswith(("polish:", "brainwave:"))

    # Edit inline with invalid retry then valid message
    msg_file.write_text("", encoding="utf-8")
    out_edit = io.StringIO()
    rc_edit = handle_prepare_commit_msg(
        msg_file,
        repo_root=tmp_path,
        config=cfg,
        tty_streams=(io.StringIO("e\nbad message\nwhack: custom edited message\n"), out_edit),
    )
    assert rc_edit == 0
    assert "Invalid format" in out_edit.getvalue()
    assert msg_file.read_text(encoding="utf-8").splitlines()[0] == "whack: custom edited message"

    # Regenerate with hint then approve
    msg_file.write_text("", encoding="utf-8")
    out_regen = io.StringIO()
    rc_regen = handle_prepare_commit_msg(
        msg_file,
        repo_root=tmp_path,
        config=cfg,
        tty_streams=(io.StringIO("r\nfocus on ui styling\na\n"), out_regen),
    )
    assert rc_regen == 0
    assert "focus on ui styling" in msg_file.read_text(encoding="utf-8")

    # Abort commit
    msg_file.write_text("", encoding="utf-8")
    rc_abort = handle_prepare_commit_msg(
        msg_file,
        repo_root=tmp_path,
        config=cfg,
        tty_streams=(io.StringIO("q\n"), io.StringIO()),
    )
    assert rc_abort == 1


def test_special_sources_and_noninteractive_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "feature.py").write_text("def run(): return 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "feature.py"], cwd=tmp_path, check=True)

    cfg = WhackiestConfig(provider="heuristic")
    msg_file = tmp_path / "COMMIT_EDITMSG"

    # merge / squash / commit sources are skipped untouched
    for src in ("merge", "squash", "commit"):
        msg_file.write_text("Merge branch 'x'\n", encoding="utf-8")
        assert handle_prepare_commit_msg(msg_file, src, repo_root=tmp_path, config=cfg) == 0
        assert msg_file.read_text(encoding="utf-8") == "Merge branch 'x'\n"

    # Valid -m fast-pass
    msg_file.write_text("whack: add fast pass\n", encoding="utf-8")
    assert handle_prepare_commit_msg(msg_file, "message", repo_root=tmp_path, config=cfg) == 0
    assert msg_file.read_text(encoding="utf-8") == "whack: add fast pass\n"

    # Non-conforming -m interactively can keep or accept suggestion
    msg_file.write_text("wip stuff\n", encoding="utf-8")
    rc = handle_prepare_commit_msg(
        msg_file,
        "message",
        repo_root=tmp_path,
        config=cfg,
        tty_streams=(io.StringIO("a\n"), io.StringIO()),
    )
    assert rc == 0
    assert msg_file.read_text(encoding="utf-8").splitlines()[0].startswith("whack:")

    # Non-interactive fallback writes top suggestion + comment metadata
    monkeypatch.setenv("WHACKIEST_NONINTERACTIVE", "1")
    msg_file.write_text("# Please enter commit message\n", encoding="utf-8")
    rc_nonint = handle_prepare_commit_msg(
        msg_file,
        None,
        repo_root=tmp_path,
        config=cfg,
        llm_client=LLMClient(cfg),
    )
    assert rc_nonint == 0
    written = msg_file.read_text(encoding="utf-8")
    assert written.splitlines()[0].startswith("whack:")
    assert "# wHACKiest provider: heuristic" in written


def test_hook_installer_end_to_end_with_git_commit(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)

    # Pre-existing hook that appends a trailer so we verify chaining.
    existing_hook = hooks_dir / "prepare-commit-msg"
    existing_hook.write_text(
        "#!/usr/bin/env sh\necho 'Chained-By: existing-hook' >> \"$1\"\n",
        encoding="utf-8",
    )
    existing_hook.chmod(0o755)

    dry = install_hook(tmp_path, dry_run=True)
    assert any("backup" in item for item in dry)
    assert existing_hook.exists()

    actions = install_hook(tmp_path)
    assert any("write" in item for item in actions)
    backup = hooks_dir / f"prepare-commit-msg{BACKUP_SUFFIX}"
    assert backup.is_file()
    assert existing_hook.is_file()

    # Stage a docs file and commit non-interactively using the installed hook.
    (tmp_path / "README.md").write_text("# Demo\n\nDocs update.\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=tmp_path, check=True)

    env = {
        **os.environ,
        "WHACKIEST_NONINTERACTIVE": "1",
        "WHACKIEST_PROVIDER": "heuristic",
        "GIT_EDITOR": "true",
    }
    commit_proc = subprocess.run(
        ["git", "commit"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert commit_proc.returncode == 0, commit_proc.stderr
    log_body = subprocess.run(
        ["git", "log", "-1", "--pretty=%B"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert log_body.splitlines()[0].startswith("scribble: ")
    assert "Chained-By: existing-hook" in log_body

    # Uninstall restores original hook cleanly.
    uninstall_actions = uninstall_hook(tmp_path)
    assert any("restore" in item for item in uninstall_actions)
    assert not backup.exists()
    assert "Chained-By: existing-hook" in existing_hook.read_text(encoding="utf-8")
