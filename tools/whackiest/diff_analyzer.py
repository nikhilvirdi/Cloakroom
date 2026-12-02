"""Staged Git diff extractor, noise/secret filter, and deterministic signal scorer."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from tools.whackiest.config import PREFIX_ORDER, WhackiestConfig

LOCKFILE_NAMES: Final[frozenset[str]] = frozenset(
    {
        "uv.lock",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "poetry.lock",
        "cargo.lock",
        "gemfile.lock",
        "composer.lock",
        "pipfile.lock",
    }
)

BINARY_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".pyc",
        ".pyo",
        ".so",
        ".dylib",
        ".dll",
        ".exe",
        ".bin",
        ".pt",
        ".pth",
        ".ckpt",
        ".safetensors",
        ".onnx",
        ".db",
        ".sqlite",
        ".sqlite3",
    }
)

SECRET_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".pem", ".key", ".pfx", ".p12", ".jks", ".keystore", ".kdbx", ".secret", ".token"}
)

INLINE_SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:sk|pk|rk)-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{16,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*"),
    re.compile(
        r"(?i)\b(api[_-]?key|secret[_-]?key|access[_-]?token|password)\s*[:=]\s*['\"][^'\"\n]{8,}['\"]"
    ),
)

_DOC_EXTENSIONS: Final[frozenset[str]] = frozenset({".md", ".rst", ".txt", ".adoc"})
_UI_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {".css", ".scss", ".sass", ".less", ".tsx", ".jsx", ".vue", ".svelte", ".html"}
)
_CODE_EXTENSIONS: Final[frozenset[str]] = frozenset(
    {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".go",
        ".rs",
        ".java",
        ".kt",
        ".rb",
        ".php",
        ".cs",
        ".cpp",
        ".c",
        ".h",
        ".sh",
    }
)

_ML_KEYWORDS: Final[re.Pattern[str]] = re.compile(
    r"(?<![a-z0-9])(?:torch|pytorch|tensorflow|keras|transformers|sklearn|scikit-learn|onnx|"
    r"langchain|sentence_transformers|embedding|embeddings|vectorstore|rag|llm|"
    r"tokenizer|epoch|loss|accuracy|f1_score|predict|inference|model\.fit|model\.eval)(?![a-z0-9])",
    re.IGNORECASE,
)
_PERF_KEYWORDS: Final[re.Pattern[str]] = re.compile(
    r"(?<![a-z0-9])(?:cache|lru_cache|memoize|batch|async|await|asyncio|gather|pool|"
    r"benchmark|latency|p95|p50|throughput|index|optimize|vectorize|concurrency)(?![a-z0-9])",
    re.IGNORECASE,
)
_BUGFIX_KEYWORDS: Final[re.Pattern[str]] = re.compile(
    r"(?<![a-z0-9])(?:fix|fixes|fixed|bug|hotfix|crash|traceback|null|none|guard|fallback|"
    r"timeout|retry|overflow|race|deadlock|regression|sanitize|escape)(?![a-z0-9])",
    re.IGNORECASE,
)
_UI_KEYWORDS: Final[re.Pattern[str]] = re.compile(
    r"\b(className|tailwind|flexbox|grid-cols|padding|margin|theme|dark-mode|"
    r"responsive|aria-label|layout|navbar|sidebar|modal|tooltip|button|css|scss)\b",
    re.IGNORECASE,
)
_REFACTOR_KEYWORDS: Final[re.Pattern[str]] = re.compile(
    r"\b(refactor|rename|extract|interface|protocol|port|adapter|decouple|cleanup|split)\b",
    re.IGNORECASE,
)
_FEATURE_KEYWORDS: Final[re.Pattern[str]] = re.compile(
    r"\b(add|implement|create|support|endpoint|route|command|subcommand|cli|"
    r"oauth|login|webhook|middleware|register|feature)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ChangedFile:
    """Metadata and filtered diff content for one staged file."""

    path: str
    status: str  # A, M, D, R, C
    added: int
    deleted: int
    is_binary: bool
    skip_reason: str | None = None
    old_path: str | None = None
    diff_excerpt: str = ""


@dataclass(frozen=True, slots=True)
class DiffAnalysis:
    """Complete staged diff analysis, redacted digest, and deterministic prefix scores."""

    has_changes: bool
    files: tuple[ChangedFile, ...]
    digest: str
    scores: dict[str, float] = field(default_factory=dict)
    ranked_prefixes: tuple[tuple[str, float], ...] = ()
    categories_detected: tuple[str, ...] = ()
    multi_category: bool = False
    total_added: int = 0
    total_deleted: int = 0
    redacted_count: int = 0


def redact_secrets(text: str) -> tuple[str, int]:
    """Replace inline secret tokens with [REDACTED] and return redaction count."""
    count = 0
    result = text
    for pattern in INLINE_SECRET_PATTERNS:
        result, n = pattern.subn("[REDACTED]", result)
        count += n
    return result, count


def is_secret_file(path: str) -> bool:
    """Return True if the path corresponds to a private key or env secret file."""
    p = Path(path)
    name = p.name.lower()
    parts = {part.lower() for part in p.parts}
    if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
        return True
    if p.suffix.lower() in SECRET_EXTENSIONS:
        return True
    return bool(parts & {"secrets", "credentials"})


def classify_skip_reason(path: str, is_binary: bool) -> str | None:
    """Return a concise skip reason for lockfiles, minified bundles, binaries, or secrets."""
    if is_secret_file(path):
        return "secret"
    p = Path(path)
    name = p.name.lower()
    if name in LOCKFILE_NAMES:
        return "lockfile"
    if name.endswith((".min.js", ".min.css", ".bundle.js")):
        return "minified"
    if is_binary or p.suffix.lower() in BINARY_EXTENSIONS:
        return "binary"
    return None


def _run_git(repo_root: Path, args: list[str]) -> bytes:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    proc = subprocess.run(
        ["git", *args],
        cwd=repo_root,
        capture_output=True,
        check=False,
        env=env,
    )
    if proc.returncode != 0:
        return b""
    return proc.stdout


def _parse_name_status_z(raw: bytes) -> dict[str, tuple[str, str | None]]:
    """Parse `git diff --cached --name-status -M -z` output."""
    tokens = [tok.decode("utf-8", errors="replace") for tok in raw.split(b"\x00") if tok]
    result: dict[str, tuple[str, str | None]] = {}
    idx = 0
    while idx < len(tokens):
        status_tok = tokens[idx]
        idx += 1
        code = status_tok[:1]
        if code in {"R", "C"} and idx + 1 < len(tokens):
            old_path = tokens[idx]
            new_path = tokens[idx + 1]
            idx += 2
            result[new_path] = (code, old_path)
        elif idx < len(tokens):
            path = tokens[idx]
            idx += 1
            result[path] = (code, None)
    return result


def _parse_numstat_z(raw: bytes) -> dict[str, tuple[int, int, bool]]:
    """Parse `git diff --cached --numstat -M -z` output."""
    parts = raw.split(b"\x00")
    stats: dict[str, tuple[int, int, bool]] = {}
    idx = 0
    while idx < len(parts):
        entry = parts[idx].decode("utf-8", errors="replace")
        idx += 1
        if not entry:
            continue
        cols = entry.split("\t")
        if len(cols) < 3:
            continue
        add_s, del_s, path_field = cols[0], cols[1], cols[2]
        is_binary = add_s == "-" or del_s == "-"
        added = 0 if is_binary else int(add_s)
        deleted = 0 if is_binary else int(del_s)
        # In -z numstat, renames have an empty third tab column followed by two NUL-separated paths.
        if path_field == "" and idx + 1 < len(parts):
            _old = parts[idx].decode("utf-8", errors="replace")
            new_path = parts[idx + 1].decode("utf-8", errors="replace")
            idx += 2
            stats[new_path] = (added, deleted, is_binary)
        else:
            stats[path_field] = (added, deleted, is_binary)
    return stats


def _is_test_path(path: str) -> bool:
    p = Path(path)
    lower = path.lower()
    parts = {part.lower() for part in p.parts}
    return (
        "tests" in parts
        or "test" in parts
        or "__tests__" in parts
        or p.name.startswith("test_")
        or p.name.endswith(
            ("_test.py", "_test.go", ".test.ts", ".test.tsx", ".test.js", ".spec.ts", ".spec.js")
        )
        or "/tests/" in lower
    )


def _is_doc_path(path: str) -> bool:
    p = Path(path)
    parts = {part.lower() for part in p.parts}
    return (
        p.suffix.lower() in _DOC_EXTENSIONS
        or "docs" in parts
        or p.name.lower().startswith(("readme", "changelog", "license", "contributing"))
    )


def _is_experiment_path(path: str) -> bool:
    p = Path(path)
    parts = {part.lower() for part in p.parts}
    return p.suffix.lower() == ".ipynb" or bool(
        parts & {"experiments", "experiment", "notebooks", "prototypes", "prototype", "scratch"}
    )


def _is_ui_path(path: str) -> bool:
    p = Path(path)
    parts = {part.lower() for part in p.parts}
    return p.suffix.lower() in _UI_EXTENSIONS or bool(
        parts & {"components", "pages", "styles", "css", "ui", "frontend", "templates"}
    )


def _is_ml_path(path: str) -> bool:
    p = Path(path)
    parts = {part.lower() for part in p.parts}
    name = p.name.lower()
    return bool(
        parts & {"ml", "models", "training", "inference", "rag", "embeddings", "datasets"}
    ) or any(tok in name for tok in ("model", "train", "predict", "infer", "embed", "eval"))


def _added_removed_lines(diff_text: str) -> tuple[str, str]:
    added_lines: list[str] = []
    removed_lines: list[str] = []
    for line in diff_text.splitlines():
        if line.startswith(("+++", "---", "@@")):
            continue
        if line.startswith("+"):
            added_lines.append(line[1:])
        elif line.startswith("-"):
            removed_lines.append(line[1:])
    return "\n".join(added_lines), "\n".join(removed_lines)


def _is_comment_or_docstring_only(diff_text: str) -> bool:
    added, removed = _added_removed_lines(diff_text)
    lines = [ln.strip() for ln in (added + "\n" + removed).splitlines() if ln.strip()]
    if not lines:
        return False
    return all(ln.startswith(("#", "//", "/*", "*", '"""', "'''")) for ln in lines)


def score_staged_files(files: tuple[ChangedFile, ...]) -> tuple[dict[str, float], bool]:
    """Compute deterministic scores across all 9 wHACKiest prefixes and multi-category flag."""
    scores: dict[str, float] = {prefix: 0.0 for prefix in PREFIX_ORDER}
    if not files:
        return scores, False

    test_files = 0
    doc_files = 0
    non_test_non_doc_code = 0

    for item in files:
        path = item.path
        ext = Path(path).suffix.lower()
        is_test = _is_test_path(path)
        is_doc = _is_doc_path(path)
        is_exp = _is_experiment_path(path)
        is_ui = _is_ui_path(path)
        is_ml = _is_ml_path(path)

        if is_test:
            test_files += 1
            scores["checkpoint"] += 3.0
        elif is_doc:
            doc_files += 1
            scores["scribble"] += 3.0
        elif ext in _CODE_EXTENSIONS or is_ui or is_exp:
            non_test_non_doc_code += 1

        if is_exp:
            scores["experiment"] += 3.5

        if is_ui and not is_test:
            scores["polish"] += 2.5

        if is_ml and not is_test:
            scores["brainwave"] += 2.5

        if item.status == "R":
            scores["blueprint"] += 3.0

        if item.skip_reason == "lockfile":
            scores["blueprint"] += 0.4
            continue

        added_text, removed_text = _added_removed_lines(item.diff_excerpt)
        combined = f"{added_text}\n{removed_text}"

        if not is_doc and not is_test and _is_comment_or_docstring_only(item.diff_excerpt):
            scores["scribble"] += 2.5

        if not is_test and not is_doc:
            ml_hits = len(_ML_KEYWORDS.findall(added_text))
            if ml_hits:
                scores["brainwave"] += min(4.0, 1.5 + 0.6 * ml_hits)

            perf_hits = len(_PERF_KEYWORDS.findall(added_text))
            if perf_hits:
                scores["tune"] += min(3.5, 1.2 + 0.5 * perf_hits)

            ui_hits = len(_UI_KEYWORDS.findall(combined))
            if ui_hits:
                scores["polish"] += min(3.5, 1.0 + 0.5 * ui_hits)

            bug_hits = len(_BUGFIX_KEYWORDS.findall(combined))
            has_guard = bool(
                re.search(r"\b(if\s+.+\s+is\s+None|try:|except\b|raise\b|!==\s*null)", added_text)
            )
            if bug_hits or has_guard:
                scores["unbreak"] += min(4.0, 1.2 + 0.5 * bug_hits + (1.0 if has_guard else 0.0))

            refactor_hits = len(_REFACTOR_KEYWORDS.findall(combined))
            if refactor_hits:
                scores["blueprint"] += min(3.0, 1.0 + 0.5 * refactor_hits)

            feat_hits = len(_FEATURE_KEYWORDS.findall(added_text))
            has_new_def = bool(
                re.search(
                    r"^\s*(async\s+def|def|class|export\s+(?:async\s+)?function)\b",
                    added_text,
                    re.M,
                )
            )
            if item.status == "A":
                scores["whack"] += 3.0
            elif has_new_def or feat_hits:
                scores["whack"] += min(3.5, 1.0 + 0.4 * feat_hits + (1.2 if has_new_def else 0.0))

            # Fallback baseline for general code modification if no strong specialized signal emerged.
            if (
                max(
                    scores["whack"],
                    scores["unbreak"],
                    scores["polish"],
                    scores["brainwave"],
                    scores["experiment"],
                    scores["blueprint"],
                    scores["tune"],
                )
                < 1.0
            ):
                scores["whack"] += 1.0

    # Intent Dominance Rule: feature/ML/bugfix + accompanying tests -> primary intent is implementation/fix.
    if test_files > 0 and non_test_non_doc_code > 0:
        for impl_prefix in ("whack", "brainwave", "unbreak", "blueprint", "tune"):
            if scores[impl_prefix] >= 2.0:
                scores[impl_prefix] += 1.5
    elif test_files == len(files):
        scores["checkpoint"] += 2.0

    if doc_files == len(files):
        scores["scribble"] += 2.0

    significant = [prefix for prefix, val in scores.items() if val >= 2.0]
    # Multi-category if 2+ distinct non-test/non-doc domains or genuinely mixed significant signals.
    if len(significant) >= 2:
        # Don't treat simple implementation + its accompanying tests as confusing multi-category
        # unless two implementation domains both scored strongly.
        sig_set = set(significant)
        single_with_tests = non_test_non_doc_code > 0 and sig_set in (
            {"whack", "checkpoint"},
            {"unbreak", "checkpoint"},
            {"brainwave", "checkpoint"},
        )
        multi_category = not single_with_tests
    else:
        multi_category = False

    return scores, multi_category


def analyze_diff_entries(
    entries: list[tuple[str, str, int, int, bool, str | None, str]],
    *,
    max_diff_chars: int = 12_000,
    max_file_diff_chars: int = 2_500,
) -> DiffAnalysis:
    """Analyze pre-extracted staged file entries (pure helper for testing & git runner)."""
    if not entries:
        return DiffAnalysis(has_changes=False, files=(), digest="")

    processed: list[ChangedFile] = []
    total_added = 0
    total_deleted = 0
    redacted_count = 0

    for path, status, added, deleted, is_binary, old_path, raw_diff in entries:
        total_added += added
        total_deleted += deleted
        skip_reason = classify_skip_reason(path, is_binary)
        excerpt = ""
        if skip_reason is None and raw_diff:
            redacted_diff, hits = redact_secrets(raw_diff)
            redacted_count += hits
            if len(redacted_diff) > max_file_diff_chars:
                excerpt = (
                    redacted_diff[:max_file_diff_chars]
                    + f"\n... [truncated {len(redacted_diff) - max_file_diff_chars} chars]"
                )
            else:
                excerpt = redacted_diff

        processed.append(
            ChangedFile(
                path=path,
                status=status,
                added=added,
                deleted=deleted,
                is_binary=is_binary,
                skip_reason=skip_reason,
                old_path=old_path,
                diff_excerpt=excerpt,
            )
        )

    files_tuple = tuple(processed)
    scores, multi_category = score_staged_files(files_tuple)
    ranked = tuple(
        sorted(
            scores.items(),
            key=lambda kv: (-kv[1], PREFIX_ORDER.index(kv[0])),
        )
    )
    categories_detected = tuple(prefix for prefix, val in ranked if val >= 2.0)

    digest_parts: list[str] = [
        f"Staged files ({len(files_tuple)}): +{total_added}/-{total_deleted}"
    ]
    for item in files_tuple:
        if item.skip_reason == "lockfile":
            digest_parts.append(f"- lockfile updated: {item.path} (+{item.added}/-{item.deleted})")
        elif item.skip_reason == "binary":
            digest_parts.append(f"- binary changed: {item.path} [{item.status}]")
        elif item.skip_reason == "minified":
            digest_parts.append(
                f"- minified bundle changed: {item.path} (+{item.added}/-{item.deleted})"
            )
        elif item.skip_reason == "secret":
            digest_parts.append(f"- secret-bearing file redacted: {item.path} [{item.status}]")
        else:
            rename_info = f" (from {item.old_path})" if item.old_path else ""
            digest_parts.append(
                f"### {item.status} {item.path}{rename_info} (+{item.added}/-{item.deleted})"
            )
            if item.diff_excerpt:
                digest_parts.append(item.diff_excerpt)

    digest = "\n".join(digest_parts)
    if len(digest) > max_diff_chars:
        digest = digest[:max_diff_chars] + "\n... [digest truncated]"

    return DiffAnalysis(
        has_changes=True,
        files=files_tuple,
        digest=digest,
        scores=scores,
        ranked_prefixes=ranked,
        categories_detected=categories_detected,
        multi_category=multi_category,
        total_added=total_added,
        total_deleted=total_deleted,
        redacted_count=redacted_count,
    )


def analyze_staged_diff(repo_root: Path, config: WhackiestConfig | None = None) -> DiffAnalysis:
    """Inspect `git diff --cached` in repo_root and return a redacted DiffAnalysis."""
    cfg = config if config is not None else WhackiestConfig.load(repo_root)
    raw_status = _run_git(repo_root, ["diff", "--cached", "--name-status", "-M", "-z"])
    if not raw_status:
        return DiffAnalysis(has_changes=False, files=(), digest="")

    status_map = _parse_name_status_z(raw_status)
    if not status_map:
        return DiffAnalysis(has_changes=False, files=(), digest="")

    raw_numstat = _run_git(repo_root, ["diff", "--cached", "--numstat", "-M", "-z"])
    numstat_map = _parse_numstat_z(raw_numstat)

    entries: list[tuple[str, str, int, int, bool, str | None, str]] = []
    for path, (status, old_path) in status_map.items():
        added, deleted, is_binary = numstat_map.get(path, (0, 0, False))
        skip_reason = classify_skip_reason(path, is_binary)
        raw_diff = ""
        if skip_reason is None:
            diff_bytes = _run_git(
                repo_root, ["diff", "--cached", "--unified=3", "--no-color", "--", path]
            )
            raw_diff = diff_bytes.decode("utf-8", errors="replace")
        entries.append((path, status, added, deleted, is_binary, old_path, raw_diff))

    return analyze_diff_entries(
        entries,
        max_diff_chars=cfg.max_diff_chars,
        max_file_diff_chars=cfg.max_file_diff_chars,
    )
