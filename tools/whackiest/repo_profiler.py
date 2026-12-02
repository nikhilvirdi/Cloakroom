"""Cross-language repository profiler for adaptive README generation."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from tools.whackiest.config import WhackiestConfig

_NOISE_DIRS: Final[frozenset[str]] = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        "target",
        ".next",
        ".nuxt",
        "coverage",
        "htmlcov",
    }
)

_AI_ML_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "torch",
        "pytorch",
        "tensorflow",
        "keras",
        "transformers",
        "scikit-learn",
        "sklearn",
        "datasets",
        "onnx",
        "onnxruntime",
        "langchain",
        "sentence-transformers",
        "sentence_transformers",
        "rank-bm25",
        "huggingface",
        "xgboost",
        "lightgbm",
        "chromadb",
        "faiss",
        "vllm",
        "ollama",
    }
)
_FINTECH_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "ledger",
        "payment",
        "payments",
        "transaction",
        "transactions",
        "stripe",
        "plaid",
        "wallet",
        "kyc",
        "aml",
        "audit",
        "compliance",
        "bank",
        "banking",
        "invoice",
        "escrow",
        "settlement",
        "fintech",
        "cryptography",
        "vault",
        "treasury",
        "fraud",
    }
)
_WEB_APP_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "react",
        "react-dom",
        "next",
        "vue",
        "svelte",
        "vite",
        "fastapi",
        "uvicorn",
        "express",
        "flask",
        "django",
        "tailwindcss",
        "starlette",
        "axum",
        "actix-web",
        "gin-gonic",
        "frontend",
    }
)
_DEV_TOOL_TOKENS: Final[frozenset[str]] = frozenset(
    {
        "argparse",
        "click",
        "typer",
        "cobra",
        "clap",
        "mcp",
        "pre-commit",
        "pytest",
        "ruff",
        "mypy",
        "cli",
        "sdk",
        "gateway",
        "proxy",
        "linter",
        "plugin",
    }
)


@dataclass(frozen=True, slots=True)
class ProjectProfile:
    """Grounded repository metadata used to personalize README structure and content."""

    repo_name: str
    description: str
    problem_statement: str
    primary_category: str
    secondary_categories: tuple[str, ...] = ()
    is_hybrid: bool = False
    category_scores: dict[str, float] = field(default_factory=dict)
    tech_stack: tuple[str, ...] = ()
    entry_points: tuple[str, ...] = ()
    key_modules: tuple[str, ...] = ()
    verified_commands: tuple[str, ...] = ()
    docs_files: tuple[str, ...] = ()
    diagrams: tuple[str, ...] = ()
    recent_commits: tuple[str, ...] = ()
    tree_summary: tuple[str, ...] = ()


def _is_excluded(rel_posix: str, exclude_paths: tuple[str, ...]) -> bool:
    parts = rel_posix.split("/")
    if any(part in _NOISE_DIRS for part in parts):
        return True
    for excluded in exclude_paths:
        norm = excluded.strip("/").replace("\\", "/")
        if not norm:
            continue
        if rel_posix == norm or rel_posix.startswith(f"{norm}/"):
            return True
    return False


def _collect_repo_files(repo_root: Path, exclude_paths: tuple[str, ...]) -> list[Path]:
    collected: list[Path] = []
    for root, dirs, files in os.walk(repo_root):
        rel_dir = Path(root).relative_to(repo_root).as_posix()
        kept_dirs: list[str] = []
        for d in sorted(dirs):
            candidate = d if rel_dir == "." else f"{rel_dir}/{d}"
            if not _is_excluded(candidate, exclude_paths):
                kept_dirs.append(d)
        dirs[:] = kept_dirs

        for fname in sorted(files):
            candidate = fname if rel_dir == "." else f"{rel_dir}/{fname}"
            if not _is_excluded(candidate, exclude_paths):
                collected.append(Path(root) / fname)
    return collected


def _read_text_safe(path: Path, max_chars: int = 8000) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[:max_chars]


def _extract_readme_intro(readme_path: Path) -> str:
    if not readme_path.is_file():
        return ""
    text = _read_text_safe(readme_path, max_chars=4000)
    lines: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            if lines:
                break
            continue
        if stripped.startswith(("#", "![", "[![", "<img", "---", "<!--")):
            continue
        lines.append(stripped)
        if len(" ".join(lines)) >= 320:
            break
    return " ".join(lines)


def _extract_problem_statement(
    repo_root: Path, config: WhackiestConfig, existing_intro: str
) -> str:
    candidates: list[Path] = []
    if config.problem_statement_path:
        candidates.append(repo_root / config.problem_statement_path)
    candidates.extend(
        [
            repo_root / "PROBLEM_STATEMENT.md",
            repo_root / "BRIEF.md",
            repo_root / "docs" / "PROBLEM_STATEMENT.md",
        ]
    )
    for path in candidates:
        if path.is_file():
            content = _read_text_safe(path, max_chars=2500).strip()
            if content:
                return content

    cfg_path = repo_root / ".whackiest.json"
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                ps = data.get("problem_statement")
                if isinstance(ps, str) and ps.strip():
                    return ps.strip()
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            pass

    return existing_intro


def _parse_pyproject(
    path: Path,
) -> tuple[str | None, str | None, list[str], list[str]]:
    if not path.is_file():
        return None, None, [], []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None, None, [], []

    project = data.get("project")
    if not isinstance(project, dict):
        return None, None, [], []

    name = project.get("name") if isinstance(project.get("name"), str) else None
    desc = project.get("description") if isinstance(project.get("description"), str) else None
    deps: list[str] = []
    raw_deps = project.get("dependencies")
    if isinstance(raw_deps, list):
        for dep in raw_deps:
            if isinstance(dep, str):
                pkg = re.split(r"[<>=!~;\[\s]", dep.strip(), maxsplit=1)[0]
                if pkg:
                    deps.append(pkg)

    commands: list[str] = []
    scripts = project.get("scripts")
    if isinstance(scripts, dict):
        for cmd in scripts:
            if isinstance(cmd, str) and cmd.strip():
                commands.append(cmd.strip())

    return name, desc, deps, commands


def _parse_package_json(
    path: Path,
) -> tuple[str | None, str | None, list[str], list[str]]:
    if not path.is_file():
        return None, None, [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, None, [], []
    if not isinstance(data, dict):
        return None, None, [], []

    name = data.get("name") if isinstance(data.get("name"), str) else None
    desc = data.get("description") if isinstance(data.get("description"), str) else None
    deps: list[str] = []
    for section in ("dependencies", "devDependencies"):
        raw = data.get(section)
        if isinstance(raw, dict):
            deps.extend(str(k) for k in raw)

    commands: list[str] = []
    scripts = data.get("scripts")
    if isinstance(scripts, dict):
        for key in list(scripts)[:6]:
            commands.append(f"npm run {key}")
    raw_bin = data.get("bin")
    if isinstance(raw_bin, str):
        commands.append(Path(raw_bin).stem)
    elif isinstance(raw_bin, dict):
        commands.extend(str(k) for k in raw_bin)

    return name, desc, deps, commands


def _parse_cargo_toml(path: Path) -> tuple[str | None, str | None, list[str], list[str]]:
    if not path.is_file():
        return None, None, [], []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None, None, [], []

    pkg = data.get("package")
    name = pkg.get("name") if isinstance(pkg, dict) and isinstance(pkg.get("name"), str) else None
    desc = (
        pkg.get("description")
        if isinstance(pkg, dict) and isinstance(pkg.get("description"), str)
        else None
    )
    deps: list[str] = []
    raw_deps = data.get("dependencies")
    if isinstance(raw_deps, dict):
        deps.extend(str(k) for k in raw_deps)

    commands: list[str] = ["cargo build", "cargo test"]
    raw_bins = data.get("bin")
    if isinstance(raw_bins, list):
        for entry in raw_bins:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                commands.append(entry["name"])
    return name, desc, deps, commands


def _parse_go_mod(path: Path) -> tuple[str | None, list[str]]:
    if not path.is_file():
        return None, []
    text = _read_text_safe(path, max_chars=8000)
    mod_match = re.search(r"^module\s+(\S+)", text, re.M)
    name = mod_match.group(1).rsplit("/", 1)[-1] if mod_match else None
    deps = re.findall(r"^\s*([a-zA-Z0-9._-]+(?:/[a-zA-Z0-9._-]+)+)\s+v", text, re.M)
    return name, deps


def _parse_requirements(path: Path) -> list[str]:
    if not path.is_file():
        return []
    deps: list[str] = []
    for line in _read_text_safe(path, max_chars=8000).splitlines():
        clean = line.strip()
        if not clean or clean.startswith(("#", "-")):
            continue
        pkg = re.split(r"[<>=!~;\[\s]", clean, maxsplit=1)[0]
        if pkg:
            deps.append(pkg)
    return deps


def _recent_git_commits(repo_root: Path, limit: int = 15) -> tuple[str, ...]:
    if not (repo_root / ".git").exists():
        return ()
    proc = subprocess.run(
        ["git", "log", f"-n{limit}", "--oneline"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return ()
    return tuple(line.strip() for line in proc.stdout.splitlines() if line.strip())


def _build_tree_summary(rel_paths: list[str], max_items: int = 75) -> tuple[str, ...]:
    shallow = [rel for rel in rel_paths if rel.count("/") + 1 <= 3]
    shallow.sort(key=lambda p: (p.count("/"), p))
    return tuple(shallow[:max_items])


def profile_repository(repo_root: Path, config: WhackiestConfig | None = None) -> ProjectProfile:
    """Scan repo_root and produce a grounded ProjectProfile."""
    root = repo_root.resolve()
    cfg = config if config is not None else WhackiestConfig.load(root)
    files = _collect_repo_files(root, cfg.exclude_profile_paths)
    rel_paths = [f.relative_to(root).as_posix() for f in files]

    readme_intro = _extract_readme_intro(root / "README.md")
    problem_statement = _extract_problem_statement(root, cfg, readme_intro)

    name_candidates: list[str] = []
    desc_candidates: list[str] = []
    stack: list[str] = []
    commands: list[str] = []

    py_name, py_desc, py_deps, py_cmds = _parse_pyproject(root / "pyproject.toml")
    if py_name:
        name_candidates.append(py_name)
    if py_desc:
        desc_candidates.append(py_desc)
    if py_deps or (root / "pyproject.toml").is_file():
        stack.append("Python")
        stack.extend(py_deps)
    commands.extend(py_cmds)

    req_deps = _parse_requirements(root / "requirements.txt")
    if req_deps:
        if "Python" not in stack:
            stack.append("Python")
        stack.extend(req_deps)

    for pkg_json in [root / "package.json", root / "frontend" / "package.json"]:
        js_name, js_desc, js_deps, js_cmds = _parse_package_json(pkg_json)
        if js_name and pkg_json.parent == root:
            name_candidates.append(js_name)
        if js_desc and pkg_json.parent == root:
            desc_candidates.append(js_desc)
        if js_deps or pkg_json.is_file():
            stack.append("JavaScript/TypeScript")
            stack.extend(js_deps)
        if pkg_json.parent == root:
            commands.extend(js_cmds)

    rs_name, rs_desc, rs_deps, rs_cmds = _parse_cargo_toml(root / "Cargo.toml")
    if rs_name:
        name_candidates.append(rs_name)
    if rs_desc:
        desc_candidates.append(rs_desc)
    if rs_deps or (root / "Cargo.toml").is_file():
        stack.append("Rust")
        stack.extend(rs_deps)
    commands.extend(rs_cmds)

    go_name, go_deps = _parse_go_mod(root / "go.mod")
    if go_name:
        name_candidates.append(go_name)
    if go_deps or (root / "go.mod").is_file():
        stack.append("Go")
        stack.extend(go_deps)
        commands.extend(["go build ./...", "go test ./..."])

    if (root / "Dockerfile").is_file():
        stack.append("Docker")

    dedup_stack = tuple(dict.fromkeys(s for s in stack if s.strip()))
    dedup_commands = tuple(dict.fromkeys(c for c in commands if c.strip()))

    docs_files = tuple(
        rel
        for rel in rel_paths
        if rel.startswith("docs/") and rel.lower().endswith((".md", ".txt"))
    )
    diagrams = tuple(
        rel
        for rel in rel_paths
        if rel.lower().endswith((".svg", ".png", ".jpg", ".jpeg"))
        and ("diagram" in rel.lower() or rel.startswith("docs/"))
    )

    entry_points: list[str] = []
    key_modules: list[str] = []
    scores: dict[str, float] = {
        "ai_ml": 0.0,
        "fintech": 0.0,
        "web_app": 0.0,
        "dev_tool": 0.0,
    }

    # Score from dependencies and context text.
    context_blob = " ".join(
        [
            *dedup_stack,
            problem_statement,
            *desc_candidates,
            *rel_paths,
        ]
    ).lower()

    for tok in _AI_ML_TOKENS:
        if tok in context_blob:
            scores["ai_ml"] += 2.0
    for tok in _FINTECH_TOKENS:
        if tok in context_blob:
            scores["fintech"] += 2.0
    for tok in _WEB_APP_TOKENS:
        if tok in context_blob:
            scores["web_app"] += 2.0
    for tok in _DEV_TOOL_TOKENS:
        if tok in context_blob:
            scores["dev_tool"] += 2.0

    if dedup_commands:
        scores["dev_tool"] += 2.5

    # Sample across top-level directories so one large subdir (e.g. frontend/) does not starve src/.
    raw_source_files = [
        f
        for f, rel in zip(files, rel_paths, strict=True)
        if Path(rel).suffix.lower() in {".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".ipynb"}
        and not rel.startswith("tests/")
    ]
    buckets: dict[str, list[Path]] = {}
    for src_path in raw_source_files:
        top = src_path.relative_to(root).parts[0]
        buckets.setdefault(top, []).append(src_path)
    source_files: list[Path] = []
    bucket_lists = list(buckets.values())
    idx = 0
    while len(source_files) < 80 and any(idx < len(b) for b in bucket_lists):
        for b in bucket_lists:
            if idx < len(b):
                source_files.append(b[idx])
                if len(source_files) >= 80:
                    break
        idx += 1

    for src_path in source_files:
        rel = src_path.relative_to(root).as_posix()
        name_lower = src_path.name.lower()
        is_config_or_types = name_lower.endswith(
            (".d.ts", ".config.js", ".config.ts", ".config.mjs")
        )
        if not is_config_or_types and name_lower in {
            "cli.py",
            "__main__.py",
            "main.py",
            "app.py",
            "app.tsx",
            "server.py",
            "main.go",
            "main.rs",
        }:
            entry_points.append(rel)
        if (
            not is_config_or_types
            and len(key_modules) < 30
            and rel.count("/") <= 3
            and name_lower != "__init__.py"
        ):
            key_modules.append(rel)

        if src_path.suffix.lower() in {".tsx", ".jsx", ".vue", ".svelte"}:
            scores["web_app"] += 1.5

        if src_path.suffix.lower() == ".ipynb":
            scores["ai_ml"] += 3.0
            continue

        snippet = _read_text_safe(src_path, max_chars=3000).lower()
        if any(
            k in snippet
            for k in (
                "model.eval",
                "model.fit",
                "train_loader",
                "f1_score",
                "accuracy_score",
                "tokenizer",
            )
        ):
            scores["ai_ml"] += 2.0
        if any(
            k in snippet
            for k in ("transaction", "ledger", "balance", "payment", "settlement", "hmac", "aesgcm")
        ):
            scores["fintech"] += 1.8
        if any(
            k in snippet
            for k in (
                "@app.get",
                "@app.post",
                "fastapi(",
                "express(",
                "createRoot",
                "usestate",
                "useeffect",
            )
        ):
            scores["web_app"] += 1.8
        if any(
            k in snippet
            for k in (
                "argumentparser",
                "add_subparsers",
                "@click.command",
                "mcp.server",
                "stdio_server",
            )
        ):
            scores["dev_tool"] += 2.0

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    primary_category = ranked[0][0] if ranked[0][1] > 0 else "dev_tool"
    top_score = ranked[0][1]
    secondary_categories = tuple(
        cat for cat, val in ranked[1:] if top_score > 0 and val >= 3.0 and val >= top_score * 0.30
    )

    repo_name = name_candidates[0] if name_candidates else root.name
    description = (
        desc_candidates[0] if desc_candidates else (readme_intro or problem_statement[:200])
    )

    return ProjectProfile(
        repo_name=repo_name,
        description=description.strip(),
        problem_statement=problem_statement.strip(),
        primary_category=primary_category,
        secondary_categories=secondary_categories,
        is_hybrid=bool(secondary_categories),
        category_scores=scores,
        tech_stack=dedup_stack[:25],
        entry_points=tuple(dict.fromkeys(entry_points))[:12],
        key_modules=tuple(dict.fromkeys(key_modules))[:30],
        verified_commands=dedup_commands[:12],
        docs_files=docs_files[:20],
        diagrams=diagrams[:15],
        recent_commits=_recent_git_commits(root, limit=15),
        tree_summary=_build_tree_summary(rel_paths, max_items=75),
    )
