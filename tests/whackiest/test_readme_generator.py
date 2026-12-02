"""Tests for Milestone 3: fenced-code-safe README parser and adaptive generator."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import patch

from tools.whackiest.config import WhackiestConfig
from tools.whackiest.readme_generator import (
    generate_readme,
    load_humanizer_instructions,
    select_section_blueprint,
    validate_generated_readme,
)
from tools.whackiest.readme_parser import parse_readme
from tools.whackiest.repo_profiler import profile_repository

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parents[2]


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


def test_readme_parser_ignores_fenced_headings_and_detects_protected_sections() -> None:
    sample = """# MyApp

Intro summary.

## Architecture

```bash
# This is a shell comment, not a heading
## Also not a heading
echo "ok"
```

![Architecture](docs/diagrams/arch.svg)

<!-- whackiest:preserve -->
## Custom Roadmap

Keep this verbatim.
<!-- /whackiest:preserve -->

## License

MIT License
"""
    parsed = parse_readme(sample)
    assert parsed.title == "MyApp"
    titles = [s.title for s in parsed.sections]
    assert "This is a shell comment, not a heading" not in titles
    assert "Also not a heading" not in titles
    assert titles == ["Architecture", "Custom Roadmap", "License"]
    assert all(s.protected for s in parsed.sections)
    assert parsed.local_assets == ("docs/diagrams/arch.svg",)


def test_adaptive_blueprints_across_categories(tmp_path: Path) -> None:
    cfg = WhackiestConfig(provider="heuristic")

    ai_text, _, ai_prof, _ = generate_readme(
        FIXTURES_DIR / "ai_ml",
        output_path=tmp_path / "AI_README.md",
        write=True,
        config=cfg,
    )
    assert ai_prof.primary_category == "ai_ml"
    assert "## Models & Architecture" in ai_text
    assert "## Evaluation Metrics" in ai_text

    fin_text, _, fin_prof, _ = generate_readme(
        FIXTURES_DIR / "fintech",
        output_path=tmp_path / "FIN_README.md",
        write=True,
        config=cfg,
    )
    assert fin_prof.primary_category == "fintech"
    assert "## Financial Use Case" in fin_text
    assert "## Security & Compliance" in fin_text

    web_text, _, web_prof, _ = generate_readme(
        FIXTURES_DIR / "web_app",
        output_path=tmp_path / "WEB_README.md",
        write=True,
        config=cfg,
    )
    assert web_prof.primary_category == "web_app"
    assert "## Installation & Local Development" in web_text

    dev_text, _, dev_prof, _ = generate_readme(
        FIXTURES_DIR / "dev_tool",
        output_path=tmp_path / "DEV_README.md",
        write=True,
        config=cfg,
    )
    assert dev_prof.primary_category == "dev_tool"
    assert "## CLI Commands & Configuration" in dev_text


def test_hybrid_blueprint_and_llm_grounded_generation(tmp_path: Path) -> None:
    repo = tmp_path / "hybrid"
    shutil.copytree(FIXTURES_DIR / "fintech", repo)
    (repo / "frontend" / "src").mkdir(parents=True)
    (repo / "frontend" / "package.json").write_text(
        json.dumps({"name": "ui", "dependencies": {"react": "^18", "tailwindcss": "^3"}}),
        encoding="utf-8",
    )
    (repo / "frontend" / "src" / "Dashboard.tsx").write_text(
        "export function Dashboard() { return null; }\n",
        encoding="utf-8",
    )

    profile = profile_repository(repo)
    assert profile.is_hybrid is True
    blueprint = select_section_blueprint(profile)
    assert len(blueprint) >= 6

    cfg = WhackiestConfig(provider="ollama")

    def fake_ollama(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        if req.full_url.endswith("/api/tags"):
            return _FakeHTTPResponse({"models": [{"name": "qwen2.5-coder:7b"}]})
        return _FakeHTTPResponse(
            {
                "message": {
                    "content": json.dumps(
                        {
                            "tagline": "Escrow ledger with interactive React dashboard.",
                            "sections": [
                                {"title": title, "body": f"Grounded content for {title}."}
                                for title in blueprint
                            ],
                        }
                    )
                }
            }
        )

    with patch("urllib.request.urlopen", side_effect=fake_ollama):
        generated, changed, _, provider = generate_readme(repo, write=True, config=cfg)

    assert changed is True
    assert provider == "ollama/qwen2.5-coder:7b"
    assert "Grounded content for" in generated


def test_preserves_diagrams_badges_license_and_is_idempotent(tmp_path: Path) -> None:
    repo = tmp_path / "proj"
    shutil.copytree(FIXTURES_DIR / "dev_tool", repo)
    existing = """# envguard-cli

![CI](https://img.shields.io/badge/ci-passing-green)

## Overview

Old overview.

## Architecture

![Arch](docs/diagrams/architecture.svg)

<!-- whackiest:preserve -->
## Team Notes

Handwritten hackathon notes.
<!-- /whackiest:preserve -->

## License

MIT
"""
    readme = repo / "README.md"
    readme.write_text(existing, encoding="utf-8")
    cfg = WhackiestConfig(provider="heuristic")

    first_text, first_changed, _, _ = generate_readme(repo, write=True, config=cfg)
    assert first_changed is True
    assert "docs/diagrams/architecture.svg" in first_text
    assert "Handwritten hackathon notes." in first_text
    assert "MIT" in first_text
    assert "img.shields.io" in first_text

    # Second run must be idempotent (changed=False).
    second_text, second_changed, _, _ = generate_readme(repo, write=True, config=cfg)
    assert second_changed is False
    assert second_text == first_text


def test_dry_run_against_cloakroom_preserves_diagrams() -> None:
    cfg = WhackiestConfig(provider="heuristic")
    generated, _, profile, _ = generate_readme(REPO_ROOT, write=False, config=cfg)
    assert profile.repo_name == "cloakroom"
    assert "docs/diagrams/architecture.svg" in generated
    assert "docs/diagrams/cloak-pipeline.svg" in generated
    assert "MIT" in generated


def test_load_humanizer_instructions_strips_frontmatter_and_handles_missing(tmp_path: Path) -> None:
    loaded = load_humanizer_instructions()
    assert loaded is not None
    assert not loaded.startswith("---")
    assert "Humanize Text" in loaded

    missing = load_humanizer_instructions(tmp_path / "does_not_exist.md")
    assert missing is None


def test_humanizer_pass_uses_low_temp_preserves_protected_and_falls_back_on_broken_invariants(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "proj"
    shutil.copytree(FIXTURES_DIR / "dev_tool", repo)
    existing = """# envguard-cli

## Architecture

![Arch](docs/diagrams/architecture.svg)

<!-- whackiest:preserve -->
## Team Notes

Handwritten notes with `envguard` intact.
<!-- /whackiest:preserve -->

## License

MIT
"""
    (repo / "README.md").write_text(existing, encoding="utf-8")

    blueprint = select_section_blueprint(profile_repository(repo))
    chat_requests: list[dict[str, Any]] = []

    def fake_ollama(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        if req.full_url.endswith("/api/tags"):
            return _FakeHTTPResponse({"models": [{"name": "qwen2.5-coder:7b"}]})
        payload = json.loads(req.data.decode("utf-8"))
        chat_requests.append(payload)

        if len(chat_requests) == 1:
            return _FakeHTTPResponse(
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "tagline": "Validate env schemas via `envguard`.",
                                "sections": [
                                    {
                                        "title": "Overview",
                                        "body": "Envguard serves as a robust solution in `src/envguard/cli.py`.",
                                    },
                                    {
                                        "title": "CLI Commands & Configuration",
                                        "body": (
                                            "Run `envguard` from the shell:\n\n"
                                            "```bash\nenvguard --help\n```\n\n"
                                            "| Flag | Purpose |\n| --- | --- |\n| `--help` | Show help |"
                                        ),
                                    },
                                    *[
                                        {
                                            "title": t,
                                            "body": f"Details for {t} in `pyproject.toml`.",
                                        }
                                        for t in blueprint
                                        if t not in {"Overview", "CLI Commands & Configuration"}
                                    ],
                                ],
                            }
                        )
                    }
                }
            )

        # Second pass: humanizer rewrites Overview cleanly, but corrupts the fenced block
        # in CLI Commands & Configuration so deterministic invariant check must reject that section.
        return _FakeHTTPResponse(
            {
                "message": {
                    "content": json.dumps(
                        {
                            "tagline": "Validate env schemas with `envguard`.",
                            "sections": [
                                {
                                    "title": "Overview",
                                    "body": "Envguard checks schemas in `src/envguard/cli.py`.",
                                },
                                {
                                    "title": "CLI Commands & Configuration",
                                    "body": "Run `envguard` without the code block.",
                                },
                            ],
                        }
                    )
                }
            }
        )

    cfg = WhackiestConfig(provider="ollama", humanize_readme=True)
    with patch("urllib.request.urlopen", side_effect=fake_ollama):
        generated, changed, _, provider = generate_readme(repo, write=True, config=cfg)

    assert changed is True
    assert provider == "ollama/qwen2.5-coder:7b"
    assert len(chat_requests) == 2

    # Second pass uses temperature 0.2 and excludes protected Architecture section.
    humanizer_req = chat_requests[1]
    assert humanizer_req["options"]["temperature"] == 0.2
    user_content = humanizer_req["messages"][1]["content"]
    assert '"title": "Architecture"' not in user_content
    assert '"title": "Team Notes"' not in user_content

    # Cleanly humanized prose applied to Overview, while corrupted section fell back to code+table.
    assert "Envguard checks schemas in `src/envguard/cli.py`." in generated
    assert "```bash\nenvguard --help\n```" in generated
    assert "| `--help` | Show help |" in generated

    # Protected sections & assets preserved verbatim.
    assert "![Arch](docs/diagrams/architecture.svg)" in generated
    assert "Handwritten notes with `envguard` intact." in generated
    assert "## License\n\nMIT" in generated

    # validate_generated_readme still enforces asset integrity after humanization.
    parsed_existing = parse_readme(existing)
    broken = generated.replace("![Arch](docs/diagrams/architecture.svg)", "")
    repaired = validate_generated_readme(broken, parsed_existing)
    assert "docs/diagrams/architecture.svg" in repaired


def test_humanizer_skips_when_disabled_or_missing_prompt(tmp_path: Path) -> None:
    repo = tmp_path / "proj"
    shutil.copytree(FIXTURES_DIR / "dev_tool", repo)
    chat_calls = 0

    def fake_ollama(req: Any, timeout: float = 0) -> _FakeHTTPResponse:
        nonlocal chat_calls
        if req.full_url.endswith("/api/tags"):
            return _FakeHTTPResponse({"models": [{"name": "qwen2.5-coder:7b"}]})
        chat_calls += 1
        return _FakeHTTPResponse(
            {
                "message": {
                    "content": json.dumps(
                        {
                            "tagline": "Dev tool.",
                            "sections": [{"title": "Overview", "body": "Plain overview."}],
                        }
                    )
                }
            }
        )

    # Skipped when humanize=False
    with patch("urllib.request.urlopen", side_effect=fake_ollama):
        generate_readme(
            repo,
            write=False,
            config=WhackiestConfig(provider="ollama"),
            humanize=False,
        )
    assert chat_calls == 1

    # Skipped when prompt file is absent
    chat_calls = 0
    with patch("urllib.request.urlopen", side_effect=fake_ollama):
        generate_readme(
            repo,
            write=False,
            config=WhackiestConfig(provider="ollama"),
            humanizer_prompt_path=tmp_path / "missing.md",
        )
    assert chat_calls == 1
