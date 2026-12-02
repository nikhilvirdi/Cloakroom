"""Configuration, wHACKiest commit taxonomy, and runtime settings."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

PREFIXES: Final[dict[str, str]] = {
    "whack": "New features",
    "unbreak": "Bug fixes",
    "polish": "UI/UX improvements",
    "brainwave": "AI/ML implementations",
    "experiment": "Experiments and prototypes",
    "blueprint": "Architecture and refactoring",
    "scribble": "Documentation",
    "tune": "Performance improvements",
    "checkpoint": "Testing and validation",
}

PREFIX_ORDER: Final[tuple[str, ...]] = (
    "whack",
    "unbreak",
    "polish",
    "brainwave",
    "experiment",
    "blueprint",
    "scribble",
    "tune",
    "checkpoint",
)

COMMIT_MESSAGE_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^(whack|unbreak|polish|brainwave|experiment|blueprint|scribble|tune|checkpoint):\s+\S.*$"
)

DEFAULT_EXCLUDE_PROFILE_PATHS: Final[tuple[str, ...]] = (
    "tools/whackiest",
    "tests/whackiest",
    "Brownie1.pdf",
    "brownie_challenge_1_implementation_plan.md",
    ".git",
    "node_modules",
    ".venv",
    "__pycache__",
    "dist",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
)

VALID_PROVIDERS: Final[frozenset[str]] = frozenset(
    {"auto", "ollama", "gemini", "openai", "heuristic"}
)


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return value if value > 0 else default


@dataclass(frozen=True, slots=True)
class WhackiestConfig:
    """Runtime settings loaded from environment variables and optional .whackiest.json."""

    provider: str = "auto"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5-coder:7b"
    gemini_model: str = "gemini-2.5-flash"
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    hook_timeout_sec: int = 25
    readme_timeout_sec: int = 90
    max_diff_chars: int = 12_000
    max_file_diff_chars: int = 2_500
    exclude_profile_paths: tuple[str, ...] = field(
        default_factory=lambda: DEFAULT_EXCLUDE_PROFILE_PATHS
    )
    problem_statement_path: str | None = None
    readme_mode: str = "commit"
    humanize_readme: bool = True

    @classmethod
    def load(cls, repo_root: Path | None = None) -> WhackiestConfig:
        """Load config from optional .whackiest.json overridden by environment variables."""
        file_data: dict[str, object] = {}
        if repo_root is not None:
            cfg_path = repo_root / ".whackiest.json"
            if cfg_path.is_file():
                try:
                    loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        file_data = loaded
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    file_data = {}

        def _str(key: str, env_name: str, default: str) -> str:
            env_val = os.environ.get(env_name)
            if env_val is not None and env_val.strip():
                return env_val.strip()
            file_val = file_data.get(key)
            if isinstance(file_val, str) and file_val.strip():
                return file_val.strip()
            return default

        def _int(key: str, env_name: str, default: int) -> int:
            env_val = os.environ.get(env_name)
            if env_val is not None and env_val.strip():
                return _int_env(env_name, default)
            file_val = file_data.get(key)
            if isinstance(file_val, int) and not isinstance(file_val, bool) and file_val > 0:
                return file_val
            return default

        provider = _str("provider", "WHACKIEST_PROVIDER", "auto").lower()
        if provider not in VALID_PROVIDERS:
            provider = "auto"

        openai_base = os.environ.get("WHACKIEST_LLM_BASE_URL") or os.environ.get(
            "WHACKIEST_OPENAI_BASE_URL"
        )
        if not openai_base or not openai_base.strip():
            raw_base = file_data.get("openai_base_url")
            openai_base = (
                raw_base.strip()
                if isinstance(raw_base, str) and raw_base.strip()
                else "https://api.openai.com/v1"
            )

        excludes = list(DEFAULT_EXCLUDE_PROFILE_PATHS)
        raw_excludes = file_data.get("exclude_profile_paths")
        if isinstance(raw_excludes, list):
            for entry in raw_excludes:
                if isinstance(entry, str) and entry.strip() and entry.strip() not in excludes:
                    excludes.append(entry.strip())

        raw_problem = _str("problem_statement_path", "WHACKIEST_PROBLEM_STATEMENT", "")
        problem_path = raw_problem if raw_problem else None

        readme_mode = _str("readme_mode", "WHACKIEST_README_MODE", "commit").lower()
        if readme_mode not in {"commit", "pr"}:
            readme_mode = "commit"

        humanize_readme = True
        env_humanize = os.environ.get("WHACKIEST_HUMANIZE_README")
        if env_humanize is not None and env_humanize.strip():
            humanize_readme = env_humanize.strip().lower() not in {"0", "false", "no", "off"}
        else:
            file_humanize = file_data.get("humanize_readme")
            if isinstance(file_humanize, bool):
                humanize_readme = file_humanize

        return cls(
            provider=provider,
            ollama_base_url=_str(
                "ollama_base_url", "WHACKIEST_OLLAMA_BASE_URL", "http://localhost:11434"
            ).rstrip("/"),
            ollama_model=_str("ollama_model", "WHACKIEST_OLLAMA_MODEL", "qwen2.5-coder:7b"),
            gemini_model=_str("gemini_model", "WHACKIEST_GEMINI_MODEL", "gemini-2.5-flash"),
            openai_model=_str("openai_model", "WHACKIEST_OPENAI_MODEL", "gpt-4o-mini"),
            openai_base_url=openai_base.strip().rstrip("/"),
            hook_timeout_sec=_int("hook_timeout_sec", "WHACKIEST_HOOK_TIMEOUT", 25),
            readme_timeout_sec=_int("readme_timeout_sec", "WHACKIEST_README_TIMEOUT", 90),
            max_diff_chars=_int("max_diff_chars", "WHACKIEST_MAX_DIFF_CHARS", 12_000),
            max_file_diff_chars=_int("max_file_diff_chars", "WHACKIEST_MAX_FILE_DIFF_CHARS", 2_500),
            exclude_profile_paths=tuple(excludes),
            problem_statement_path=problem_path,
            readme_mode=readme_mode,
            humanize_readme=humanize_readme,
        )
