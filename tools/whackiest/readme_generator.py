"""Adaptive, non-destructive README generator grounded in ProjectProfile."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Final

from tools.whackiest.config import WhackiestConfig
from tools.whackiest.diff_analyzer import redact_secrets
from tools.whackiest.llm_client import LLMClient
from tools.whackiest.readme_parser import (
    ParsedReadme,
    ReadmeSection,
    extract_local_assets,
    parse_readme,
)
from tools.whackiest.repo_profiler import ProjectProfile, profile_repository

CATEGORY_BLUEPRINTS: Final[dict[str, tuple[str, ...]]] = {
    "ai_ml": (
        "Overview",
        "Models & Architecture",
        "Datasets",
        "Training & Inference",
        "Evaluation Metrics",
        "Setup & Usage",
    ),
    "fintech": (
        "Overview",
        "Financial Use Case",
        "Transaction & Ledger Workflow",
        "Security & Compliance",
        "Architecture",
        "Setup & Usage",
    ),
    "web_app": (
        "Overview",
        "Key Features",
        "System Architecture",
        "Tech Stack",
        "Installation & Local Development",
        "Usage",
    ),
    "dev_tool": (
        "Overview",
        "Key Capabilities",
        "Architecture",
        "Installation",
        "CLI Commands & Configuration",
        "Integrations",
    ),
}

_HYBRID_ADDITIONS: Final[dict[str, tuple[str, ...]]] = {
    "ai_ml": ("Models & Architecture", "Evaluation Metrics"),
    "fintech": ("Security & Compliance", "Transaction & Ledger Workflow"),
    "web_app": ("Key Features", "Tech Stack"),
    "dev_tool": ("CLI Commands & Configuration",),
}

_PROMPTS_DIR: Final[Path] = Path(__file__).resolve().parent / "prompts"
_HUMANIZER_PROMPT_CANDIDATES: Final[tuple[str, ...]] = (
    "humanise_readme.md",
    "humanize_readme.md",
)
_MAX_HUMANIZER_PROMPT_CHARS: Final[int] = 20_000
_FENCED_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"(^|\n)(`{3,}|~{3,})[^\n]*\n[\s\S]*?\n\2[ \t]*(?=\n|$)"
)
_INLINE_CODE_RE: Final[re.Pattern[str]] = re.compile(r"`([^`\n]+)`")
_MARKDOWN_LINK_RE: Final[re.Pattern[str]] = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")


def select_section_blueprint(profile: ProjectProfile) -> tuple[str, ...]:
    """Choose tailored README section headings for the detected project type."""
    base = list(CATEGORY_BLUEPRINTS.get(profile.primary_category, CATEGORY_BLUEPRINTS["dev_tool"]))
    if not profile.is_hybrid:
        return tuple(base)

    existing_lower = {s.lower() for s in base}
    insert_idx = max(1, len(base) - 2)
    for sec_cat in profile.secondary_categories:
        for candidate in _HYBRID_ADDITIONS.get(sec_cat, ()):
            if candidate.lower() not in existing_lower and len(base) < 8:
                base.insert(insert_idx, candidate)
                existing_lower.add(candidate.lower())
                insert_idx += 1
    return tuple(base)


def _normalize_markdown(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip() + "\n"


def _heuristic_section_body(title: str, profile: ProjectProfile) -> str:
    lower = title.lower()
    stack_list = ", ".join(f"`{item}`" for item in profile.tech_stack[:10]) or "Standard library"
    modules_list = (
        "\n".join(f"- `{mod}`" for mod in profile.key_modules[:8]) or "- Project root modules"
    )
    cmds_block = "\n".join(profile.verified_commands[:6])

    if "overview" in lower:
        parts = [
            profile.problem_statement or profile.description or f"{profile.repo_name} project."
        ]
        if profile.secondary_categories:
            cats = ", ".join([profile.primary_category, *profile.secondary_categories])
            parts.append(f"**Detected Profile:** `{cats}` (hybrid)")
        else:
            parts.append(f"**Detected Profile:** `{profile.primary_category}`")
        return "\n\n".join(parts)

    if "models" in lower or "training" in lower:
        ml_mods = [
            m
            for m in profile.key_modules
            if any(
                k in m.lower() for k in ("model", "train", "predict", "infer", "rag", "ml", "eval")
            )
        ]
        mod_lines = "\n".join(f"- `{m}`" for m in (ml_mods or list(profile.key_modules[:5])))
        return f"Core ML/AI stack: {stack_list}.\n\n**Pipeline Modules:**\n{mod_lines}"

    if "dataset" in lower:
        data_paths = [
            p
            for p in profile.tree_summary
            if any(k in p.lower() for k in ("data", "dataset", "corpus", "fixtures"))
        ]
        if data_paths:
            items = "\n".join(f"- `{p}`" for p in data_paths[:8])
            return f"Dataset and corpus locations present in the repository:\n{items}"
        return "Datasets are configured externally or generated via repository scripts."

    if "evaluation" in lower or "metric" in lower:
        eval_paths = [
            p
            for p in profile.tree_summary
            if any(k in p.lower() for k in ("eval", "benchmark", "metric", "test"))
        ]
        if eval_paths:
            items = "\n".join(f"- `{p}`" for p in eval_paths[:8])
            return f"Evaluation and validation paths:\n{items}"
        return "Run the repository test and evaluation suite to measure model quality and latency."

    if "financial" in lower:
        summary = (
            profile.problem_statement or profile.description or f"{profile.repo_name} workflows."
        )
        return f"{summary}\n\n**Core Stack:** {stack_list}"

    if "transaction" in lower or "ledger" in lower or "workflow" in lower:
        fin_mods = [
            m
            for m in (*profile.key_modules, *profile.tree_summary)
            if any(
                k in m.lower()
                for k in ("ledger", "pay", "bank", "tx", "vault", "policy", "wallet", "pipeline")
            )
        ]
        dedup_fin = list(dict.fromkeys(fin_mods))[:6]
        items = "\n".join(f"- `{m}`" for m in (dedup_fin or list(profile.key_modules[:6])))
        return f"**Workflow Modules:**\n{items}"

    if "security" in lower or "compliance" in lower:
        sec_docs = [d for d in profile.docs_files if "sec" in d.lower() or "threat" in d.lower()]
        lines = [
            "Security boundaries and integrity controls are implemented in local repository modules."
        ]
        if sec_docs:
            lines.append("Reference documentation: " + ", ".join(f"[{d}]({d})" for d in sec_docs))
        return "\n\n".join(lines)

    if "tech stack" in lower:
        return "\n".join(f"- `{tech}`" for tech in profile.tech_stack[:12]) or "- Local runtime"

    if "feature" in lower or "capabilit" in lower:
        bullets = [f"- `{ep}` entry point" for ep in profile.entry_points[:4]]
        if profile.recent_commits:
            bullets.extend(f"- Recent milestone: `{c}`" for c in profile.recent_commits[:3])
        if not bullets:
            bullets.append(f"- Core modules under `{profile.repo_name}` using {stack_list}")
        return "\n".join(bullets)

    if "architecture" in lower:
        lines = [f"**Tech Stack:** {stack_list}", "", "**Key Modules:**", modules_list]
        if profile.diagrams:
            lines.extend(["", "**Diagrams:**"])
            lines.extend(f"- [{Path(d).name}]({d})" for d in profile.diagrams[:6])
        return "\n".join(lines)

    if "cli" in lower or "command" in lower or "usage" in lower:
        if cmds_block:
            return f"```bash\n{cmds_block}\n```"
        if profile.entry_points:
            eps = "\n".join(f"- `{ep}`" for ep in profile.entry_points[:5])
            return f"Primary entry points:\n{eps}"
        return f"Inspect the modules in `{profile.repo_name}` for invocation details."

    if "install" in lower or "setup" in lower:
        if "Python" in profile.tech_stack:
            return (
                "```bash\nuv sync --locked\n```"
                if "pyproject.toml" in profile.tree_summary
                else "```bash\npip install -r requirements.txt\n```"
            )
        if "JavaScript/TypeScript" in profile.tech_stack:
            return "```bash\nnpm install\n```"
        if "Rust" in profile.tech_stack:
            return "```bash\ncargo build\n```"
        if "Go" in profile.tech_stack:
            return "```bash\ngo build ./...\n```"
        return "Follow standard language runtime installation for this repository."

    if "integration" in lower:
        if profile.docs_files:
            return "Documentation references:\n" + "\n".join(
                f"- [{d}]({d})" for d in profile.docs_files[:8]
            )
        return f"Designed to integrate cleanly via {stack_list}."

    return f"Built with {stack_list}.\n\n{modules_list}"


def _build_readme_prompts(
    profile: ProjectProfile,
    blueprint: tuple[str, ...],
    protected_titles: tuple[str, ...],
) -> tuple[str, str]:
    system_prompt = (
        "You are a senior software engineer writing a personalized, grounded README.md.\n"
        "Rules:\n"
        '1. Return ONLY a JSON object: {"tagline": str, "sections": [{"title": str, "body": str}]}.\n'
        "2. Generate ONLY the requested section titles in exact order.\n"
        "3. Avoid generic boilerplate ('Welcome to...', 'This amazing project...').\n"
        "4. Ground every claim, command, module path, and diagram link strictly in the provided ProjectProfile. "
        "NEVER invent API endpoints, CLI flags, benchmarks, or dependencies.\n"
        "5. Do NOT duplicate content owned by protected existing sections.\n"
    )
    payload = {
        "repo_name": profile.repo_name,
        "description": profile.description,
        "problem_statement": profile.problem_statement,
        "primary_category": profile.primary_category,
        "secondary_categories": list(profile.secondary_categories),
        "is_hybrid": profile.is_hybrid,
        "tech_stack": list(profile.tech_stack),
        "entry_points": list(profile.entry_points),
        "key_modules": list(profile.key_modules),
        "verified_commands": list(profile.verified_commands),
        "docs_files": list(profile.docs_files),
        "diagrams": list(profile.diagrams),
        "recent_commits": list(profile.recent_commits[:10]),
        "tree_summary": list(profile.tree_summary[:45]),
        "requested_sections": list(blueprint),
        "protected_existing_sections": list(protected_titles),
    }
    user_prompt = "ProjectProfile:\n" + json.dumps(payload, indent=2)
    return system_prompt, user_prompt


def _generate_managed_sections(
    profile: ProjectProfile,
    blueprint: tuple[str, ...],
    protected_titles: tuple[str, ...],
    *,
    config: WhackiestConfig,
    llm_client: LLMClient,
) -> tuple[str, list[tuple[str, str]], str]:
    sys_prompt, usr_prompt = _build_readme_prompts(profile, blueprint, protected_titles)
    data = llm_client.complete_json(sys_prompt, usr_prompt, timeout=config.readme_timeout_sec)

    tagline = profile.description or f"{profile.repo_name} ({profile.primary_category})"
    sections: list[tuple[str, str]] = []

    if isinstance(data, dict):
        raw_tagline = data.get("tagline")
        if isinstance(raw_tagline, str) and raw_tagline.strip():
            tagline = raw_tagline.strip()
        raw_sections = data.get("sections")
        by_lower: dict[str, str] = {}
        if isinstance(raw_sections, list):
            for item in raw_sections:
                if (
                    isinstance(item, dict)
                    and isinstance(item.get("title"), str)
                    and isinstance(item.get("body"), str)
                    and item["body"].strip()
                ):
                    by_lower[item["title"].strip().lower()] = item["body"].strip()
        for title in blueprint:
            body = by_lower.get(title.lower())
            if body:
                sections.append((title, body))
            else:
                sections.append((title, _heuristic_section_body(title, profile)))
        return tagline, sections, llm_client.last_provider

    for title in blueprint:
        sections.append((title, _heuristic_section_body(title, profile)))
    return tagline, sections, "heuristic"


def _title_matches(a: str, b: str) -> bool:
    return a.strip().lower() == b.strip().lower()


def load_humanizer_instructions(prompt_path: Path | None = None) -> str | None:
    """Load optional humanizer SKILL.md instructions, stripping YAML frontmatter."""
    candidates = (
        [prompt_path]
        if prompt_path is not None
        else [_PROMPTS_DIR / n for n in _HUMANIZER_PROMPT_CANDIDATES]
    )
    raw_text: str | None = None
    for path in candidates:
        if path is not None and path.is_file():
            try:
                raw_text = path.read_text(encoding="utf-8", errors="replace")
                break
            except OSError:
                return None

    if not raw_text or not raw_text.strip():
        return None

    text = raw_text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if text.startswith("---\n"):
        end_idx = text.find("\n---\n", 4)
        if end_idx != -1:
            text = text[end_idx + 5 :]

    text = text.strip()
    if not text:
        return None

    if len(text) > _MAX_HUMANIZER_PROMPT_CHARS:
        examples_idx = text.find("\n## Examples\n")
        if examples_idx != -1:
            text = text[:examples_idx].strip()
    if len(text) > _MAX_HUMANIZER_PROMPT_CHARS:
        text = text[:_MAX_HUMANIZER_PROMPT_CHARS].rstrip()
    return text or None


def _strip_fenced_blocks(text: str) -> str:
    return _FENCED_BLOCK_RE.sub("\n", text)


def _extract_fenced_blocks(text: str) -> list[str]:
    return [m.group(0).strip() for m in _FENCED_BLOCK_RE.finditer(text)]


def _extract_table_lines(text: str) -> list[str]:
    stripped = _strip_fenced_blocks(text)
    return [
        " ".join(line.strip().split())
        for line in stripped.splitlines()
        if line.strip().startswith("|") and line.strip().count("|") >= 2
    ]


def _extract_inline_code(text: str) -> set[str]:
    stripped = _strip_fenced_blocks(text)
    return {m.group(1) for m in _INLINE_CODE_RE.finditer(stripped)}


def _extract_link_targets(text: str) -> set[str]:
    stripped = _strip_fenced_blocks(text)
    return {m.group(1) for m in _MARKDOWN_LINK_RE.finditer(stripped)}


def _has_editable_prose(body: str) -> bool:
    """Return True if a section contains prose outside fenced code blocks and tables."""
    stripped = _strip_fenced_blocks(body)
    for line in stripped.splitlines():
        clean = line.strip()
        if not clean:
            continue
        if clean.startswith("|") and clean.count("|") >= 2:
            continue
        if re.fullmatch(r"[-*]\s+`[^`]+`", clean):
            continue
        return True
    return False


def _section_preserves_invariants(original: str, rewritten: str) -> bool:
    """Verify code blocks, tables, inline technical tokens, and links survived humanization."""
    clean = rewritten.strip()
    if not clean:
        return False
    if len(clean) < max(8, int(len(original.strip()) * 0.3)) or len(clean) > max(
        200, int(len(original.strip()) * 1.8)
    ):
        return False
    if _extract_fenced_blocks(original) != _extract_fenced_blocks(clean):
        return False
    if _extract_table_lines(original) != _extract_table_lines(clean):
        return False
    if not _extract_inline_code(original).issubset(_extract_inline_code(clean)):
        return False
    return _extract_link_targets(original).issubset(_extract_link_targets(clean))


def _humanize_managed_sections(
    tagline: str,
    managed_sections: list[tuple[str, str]],
    protected_titles: tuple[str, ...],
    *,
    provider: str,
    config: WhackiestConfig,
    llm_client: LLMClient,
    prompt_path: Path | None = None,
) -> tuple[str, list[tuple[str, str]]]:
    """Run a low-temperature (0.2) technical-prose humanizer pass on newly generated sections."""
    if not config.humanize_readme or provider == "heuristic":
        return tagline, managed_sections

    instructions = load_humanizer_instructions(prompt_path)
    if instructions is None:
        return tagline, managed_sections

    protected_lower = {t.strip().lower() for t in protected_titles}
    editable: list[tuple[str, str]] = [
        (title, body)
        for title, body in managed_sections
        if title.strip().lower() not in protected_lower and _has_editable_prose(body)
    ]
    if not editable and not tagline.strip():
        return tagline, managed_sections

    system_prompt = (
        "You are editing newly generated technical README prose using the humanizer rules below.\n"
        "STRICT TECHNICAL PRESERVATION RULES:\n"
        '1. Return ONLY a JSON object: {"tagline": str, "sections": [{"title": str, "body": str}]}.\n'
        "2. Edit ONLY prose phrasing to remove AI tells; keep every technical claim grounded and accurate.\n"
        "3. Preserve ALL fenced code blocks (```...```), Markdown tables, inline code spans (`...`), "
        "CLI commands, file paths, symbol names, numbers, and Markdown links [label](url) VERBATIM.\n"
        "4. Keep exact section titles and order. Never add new sections or invent facts.\n\n"
        "HUMANIZER INSTRUCTIONS:\n"
        f"{instructions}"
    )
    payload = {
        "tagline": tagline,
        "sections": [{"title": title, "body": body} for title, body in editable],
    }
    user_prompt = (
        "Humanize the prose in these newly generated README sections while preserving all code, "
        "commands, tables, paths, and links:\n" + json.dumps(payload, indent=2)
    )

    data = llm_client.complete_json(
        system_prompt,
        user_prompt,
        timeout=config.readme_timeout_sec,
        temperature=0.2,
    )
    if not isinstance(data, dict):
        return tagline, managed_sections

    new_tagline = tagline
    raw_tagline = data.get("tagline")
    if (
        isinstance(raw_tagline, str)
        and raw_tagline.strip()
        and _section_preserves_invariants(tagline, raw_tagline)
    ):
        new_tagline = raw_tagline.strip()

    rewritten_by_lower: dict[str, str] = {}
    raw_sections = data.get("sections")
    if isinstance(raw_sections, list):
        for item in raw_sections:
            if (
                isinstance(item, dict)
                and isinstance(item.get("title"), str)
                and isinstance(item.get("body"), str)
            ):
                rewritten_by_lower[item["title"].strip().lower()] = item["body"].strip()

    updated_sections: list[tuple[str, str]] = []
    for title, orig_body in managed_sections:
        if title.strip().lower() in protected_lower or not _has_editable_prose(orig_body):
            updated_sections.append((title, orig_body))
            continue
        candidate = rewritten_by_lower.get(title.strip().lower())
        if candidate and _section_preserves_invariants(orig_body, candidate):
            updated_sections.append((title, candidate))
        else:
            updated_sections.append((title, orig_body))

    return new_tagline, updated_sections


def merge_readme(
    existing: ParsedReadme,
    profile: ProjectProfile,
    tagline: str,
    managed_sections: list[tuple[str, str]],
) -> str:
    """Merge generated managed sections with preserved existing sections verbatim."""
    parts: list[str] = []

    if existing.title_line:
        parts.append(existing.title_line)
    else:
        parts.append(f"# {profile.repo_name}")

    if existing.preamble:
        parts.append(existing.preamble)
    elif tagline:
        parts.append(tagline)

    protected_sections: list[ReadmeSection] = [s for s in existing.sections if s.protected]
    protected_titles_lower = {s.title.strip().lower() for s in protected_sections}

    # Preserve protected sections that share a blueprint title in-place; append others after.
    emitted_protected: set[int] = set()
    for title, body in managed_sections:
        if title.strip().lower() in protected_titles_lower:
            for idx, sec in enumerate(protected_sections):
                if _title_matches(sec.title, title) and idx not in emitted_protected:
                    parts.append(sec.raw)
                    emitted_protected.add(idx)
                    break
        else:
            parts.append(f"## {title}\n\n{body.strip()}")

    for idx, sec in enumerate(protected_sections):
        if idx not in emitted_protected:
            parts.append(sec.raw)

    merged = "\n\n".join(part.strip() for part in parts if part.strip())
    return _normalize_markdown(merged)


def validate_generated_readme(
    generated: str,
    existing: ParsedReadme,
) -> str:
    """Redact accidental secrets and verify preserved local diagram/image assets."""
    sanitized, _ = redact_secrets(generated)
    new_assets = set(extract_local_assets(sanitized))
    missing_assets = [asset for asset in existing.local_assets if asset not in new_assets]
    if missing_assets:
        preserved_links = "\n".join(f"- ![Diagram]({asset})" for asset in missing_assets)
        sanitized = sanitized.rstrip() + f"\n\n## Diagrams\n\n{preserved_links}\n"
    return _normalize_markdown(sanitized)


def generate_readme(
    repo_root: Path,
    *,
    output_path: Path | None = None,
    write: bool = False,
    config: WhackiestConfig | None = None,
    llm_client: LLMClient | None = None,
    humanizer_prompt_path: Path | None = None,
    humanize: bool | None = None,
) -> tuple[str, bool, ProjectProfile, str]:
    """Generate personalized README content and optionally write if changed."""
    root = repo_root.resolve()
    cfg = config if config is not None else WhackiestConfig.load(root)
    if humanize is not None and humanize != cfg.humanize_readme:
        cfg = WhackiestConfig(
            provider=cfg.provider,
            ollama_base_url=cfg.ollama_base_url,
            ollama_model=cfg.ollama_model,
            gemini_model=cfg.gemini_model,
            openai_model=cfg.openai_model,
            openai_base_url=cfg.openai_base_url,
            hook_timeout_sec=cfg.hook_timeout_sec,
            readme_timeout_sec=cfg.readme_timeout_sec,
            max_diff_chars=cfg.max_diff_chars,
            max_file_diff_chars=cfg.max_file_diff_chars,
            exclude_profile_paths=cfg.exclude_profile_paths,
            problem_statement_path=cfg.problem_statement_path,
            readme_mode=cfg.readme_mode,
            humanize_readme=humanize,
        )
    client = llm_client if llm_client is not None else LLMClient(cfg)
    target = output_path if output_path is not None else (root / "README.md")

    existing_text = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
    existing_parsed = parse_readme(existing_text)

    profile = profile_repository(root, cfg)
    blueprint = select_section_blueprint(profile)
    protected_titles = tuple(s.title for s in existing_parsed.sections if s.protected)

    tagline, managed, provider = _generate_managed_sections(
        profile,
        blueprint,
        protected_titles,
        config=cfg,
        llm_client=client,
    )
    tagline, managed = _humanize_managed_sections(
        tagline,
        managed,
        protected_titles,
        provider=provider,
        config=cfg,
        llm_client=client,
        prompt_path=humanizer_prompt_path,
    )
    merged = merge_readme(existing_parsed, profile, tagline, managed)
    validated = validate_generated_readme(merged, existing_parsed)

    changed = (
        _normalize_markdown(existing_text) != validated
        if existing_text.strip()
        else bool(validated.strip())
    )
    if write and changed:
        target.write_text(validated, encoding="utf-8")

    return validated, changed, profile, provider


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for generating or previewing a personalized README.md."""
    parser = argparse.ArgumentParser(description="wHACKiest adaptive README generator")
    parser.add_argument("--repo", type=Path, default=Path("."), help="Target repository root")
    parser.add_argument("--output", type=Path, default=None, help="Output README path")
    parser.add_argument(
        "--no-humanize",
        action="store_true",
        help="Skip the optional technical-prose humanizer pass",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Print preview without writing")
    mode.add_argument("--write", action="store_true", help="Write README.md if changed")
    args = parser.parse_args(argv)

    repo = args.repo.resolve()
    output = (repo / args.output) if args.output and not args.output.is_absolute() else args.output
    content, changed, profile, provider = generate_readme(
        repo,
        output_path=output,
        write=args.write and not args.dry_run,
        humanize=False if args.no_humanize else None,
    )

    if args.dry_run or not args.write:
        sys.stdout.write(content)
    else:
        status = "updated" if changed else "unchanged"
        print(
            f"whackiest-readme: {status} ({profile.primary_category}, "
            f"hybrid={profile.is_hybrid}, provider={provider})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
