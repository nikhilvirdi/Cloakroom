"""Hybrid commit classifier and interactive /dev/tty prepare-commit-msg hook."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from tools.whackiest.config import (
    COMMIT_MESSAGE_PATTERN,
    PREFIX_ORDER,
    PREFIXES,
    WhackiestConfig,
)
from tools.whackiest.diff_analyzer import DiffAnalysis, analyze_staged_diff
from tools.whackiest.llm_client import LLMClient


@dataclass(frozen=True, slots=True)
class CommitSuggestion:
    """One candidate wHACKiest commit message."""

    prefix: str
    description: str
    confidence: float = 0.0
    reason: str = ""

    def format_message(self) -> str:
        """Format as `<prefix>: <description>`."""
        return f"{self.prefix}: {self.description}"


@dataclass(frozen=True, slots=True)
class ClassificationResult:
    """Primary classification plus ranked alternatives for ambiguous or mixed diffs."""

    primary: CommitSuggestion
    alternatives: tuple[CommitSuggestion, ...] = ()
    multi_category: bool = False
    split_suggestion: str = ""
    provider: str = "heuristic"


def sanitize_description(raw: str, prefix: str | None = None) -> str:
    """Normalize a commit description to a concise, single-line imperative phrase."""
    text = " ".join(raw.replace("\r", " ").replace("\n", " ").split()).strip()
    # Remove any accidental `<prefix>:` repeated by an LLM.
    leading = re.match(
        r"^(whack|unbreak|polish|brainwave|experiment|blueprint|scribble|tune|checkpoint)\s*:\s*",
        text,
        re.IGNORECASE,
    )
    if leading:
        text = text[leading.end() :].strip()
    if prefix and text.lower().startswith(f"{prefix}:"):
        text = text[len(prefix) + 1 :].strip()

    text = text.strip("`\"'").rstrip(".")
    if not text:
        return "update project files"

    # Lowercase leading word unless it looks like an uppercase acronym (e.g. API, CLI, UI).
    first_word = text.split(" ", 1)[0]
    if len(first_word) > 1 and first_word[:2].isupper():
        pass
    elif text[0].isupper():
        text = text[0].lower() + text[1:]

    if len(text) > 72:
        clipped = text[:72].rsplit(" ", 1)[0].strip()
        text = clipped if len(clipped) >= 20 else text[:72].strip()
    return text


def _subject_from_files(analysis: DiffAnalysis, *, exclude_tests: bool = False) -> str:
    paths = [
        item.path
        for item in analysis.files
        if not (exclude_tests and "test" in Path(item.path).name.lower())
    ]
    if not paths:
        paths = [item.path for item in analysis.files]
    if not paths:
        return "project files"

    stems: list[str] = []
    for raw_path in paths:
        p = Path(raw_path)
        stem = p.stem.replace("_", " ").replace("-", " ").strip()
        if stem in {"__init__", "index", "main", "mod", "lib"} and p.parent.name:
            stem = p.parent.name.replace("_", " ").replace("-", " ").strip()
        if stem and stem not in stems:
            stems.append(stem)
        if len(stems) == 2:
            break

    label = " and ".join(stems) if stems else "project files"
    if len(paths) > 2:
        return f"{label} and {len(paths) - 2} more files"
    return label


def _heuristic_description(prefix: str, analysis: DiffAnalysis) -> str:
    subject = _subject_from_files(analysis, exclude_tests=(prefix != "checkpoint"))
    all_added = all(item.status == "A" for item in analysis.files)
    all_deleted = all(item.status == "D" for item in analysis.files)
    any_renamed = any(item.status == "R" for item in analysis.files)

    if prefix == "whack":
        verb = "add" if all_added else "implement"
    elif prefix == "unbreak":
        verb = "resolve issue in"
    elif prefix == "polish":
        verb = "refine UI in"
    elif prefix == "brainwave":
        verb = "implement AI/ML logic in"
    elif prefix == "experiment":
        verb = "prototype"
    elif prefix == "blueprint":
        verb = "restructure" if any_renamed else "refactor"
    elif prefix == "scribble":
        verb = "document" if all_added else "update documentation for"
    elif prefix == "tune":
        verb = "optimize"
    elif prefix == "checkpoint":
        verb = "add tests for" if all_added else "update tests for"
    else:
        verb = "remove" if all_deleted else "update"

    return sanitize_description(f"{verb} {subject}", prefix=prefix)


def heuristic_classify(analysis: DiffAnalysis, hint: str | None = None) -> ClassificationResult:
    """Deterministic fallback classifier derived from staged diff signals."""
    if not analysis.ranked_prefixes:
        primary = CommitSuggestion(
            "whack", "update project files", confidence=0.5, reason="fallback"
        )
        return ClassificationResult(primary=primary, provider="heuristic")

    top_prefix, top_score = analysis.ranked_prefixes[0]
    total_score = sum(score for _, score in analysis.ranked_prefixes) or 1.0
    confidence = round(min(0.95, max(0.35, top_score / total_score + 0.25)), 2)

    desc = _heuristic_description(top_prefix, analysis)
    if hint and hint.strip():
        desc = sanitize_description(f"{desc} ({hint.strip()})", prefix=top_prefix)

    primary = CommitSuggestion(
        prefix=top_prefix,
        description=desc,
        confidence=confidence,
        reason=f"Matched {PREFIXES[top_prefix].lower()} signals (score {top_score:.1f}).",
    )

    alternatives: list[CommitSuggestion] = []
    for alt_prefix, alt_score in analysis.ranked_prefixes[1:]:
        if alt_score < 1.5 or len(alternatives) >= 2:
            continue
        alternatives.append(
            CommitSuggestion(
                prefix=alt_prefix,
                description=_heuristic_description(alt_prefix, analysis),
                confidence=round(min(0.9, alt_score / total_score + 0.15), 2),
                reason=f"Secondary {PREFIXES[alt_prefix].lower()} signals (score {alt_score:.1f}).",
            )
        )

    split_suggestion = ""
    if analysis.multi_category and len(analysis.categories_detected) >= 2:
        cats = ", ".join(analysis.categories_detected[:3])
        split_suggestion = (
            f"Staged diff spans multiple categories ({cats}). "
            "Consider picking the primary intent or splitting with `git add -p`."
        )

    return ClassificationResult(
        primary=primary,
        alternatives=tuple(alternatives),
        multi_category=analysis.multi_category,
        split_suggestion=split_suggestion,
        provider="heuristic",
    )


def _build_prompts(analysis: DiffAnalysis, hint: str | None = None) -> tuple[str, str]:
    taxonomy = "\n".join(f"- {name}: {desc}" for name, desc in PREFIXES.items())
    system_prompt = (
        "You are a precise Git commit classifier using the wHACKiest convention.\n"
        "Allowed prefixes:\n"
        f"{taxonomy}\n\n"
        "Rules:\n"
        "1. Return ONLY a JSON object with keys: primary, alternatives, multi_category, split_suggestion.\n"
        '2. primary must be {"prefix": str, "description": str, "confidence": float, "reason": str}.\n'
        "3. description must be lowercase imperative, concise (<= 72 chars), with NO prefix repeated.\n"
        "4. If a feature or bugfix includes its own tests, classify by the main implementation intent.\n"
        "5. If the diff genuinely spans two distinct domains (e.g. UI + ML), set multi_category=true, "
        "include up to 2 runner-up options in alternatives, and provide a short split_suggestion.\n"
    )
    score_summary = {k: round(v, 2) for k, v in analysis.ranked_prefixes[:5] if v > 0}
    user_parts = [
        f"Deterministic signal scores: {json.dumps(score_summary)}",
        f"Multi-category signal: {analysis.multi_category}",
    ]
    if hint and hint.strip():
        user_parts.append(f"Developer hint: {hint.strip()}")
    user_parts.append("Staged diff digest:\n" + analysis.digest)
    return system_prompt, "\n".join(user_parts)


def _parse_suggestion(raw: object) -> CommitSuggestion | None:
    if not isinstance(raw, dict):
        return None
    prefix = raw.get("prefix")
    desc = raw.get("description")
    if not isinstance(prefix, str) or prefix.strip().lower() not in PREFIXES:
        return None
    clean_prefix = prefix.strip().lower()
    if not isinstance(desc, str) or not desc.strip():
        return None
    clean_desc = sanitize_description(desc, prefix=clean_prefix)
    raw_conf = raw.get("confidence", 0.8)
    conf = float(raw_conf) if isinstance(raw_conf, (int, float)) else 0.8
    conf = max(0.0, min(1.0, conf))
    reason = raw.get("reason", "")
    return CommitSuggestion(
        prefix=clean_prefix,
        description=clean_desc,
        confidence=conf,
        reason=reason.strip() if isinstance(reason, str) else "",
    )


def classify_diff(
    analysis: DiffAnalysis,
    *,
    config: WhackiestConfig | None = None,
    llm_client: LLMClient | None = None,
    hint: str | None = None,
) -> ClassificationResult:
    """Classify staged diff via LLM with deterministic heuristic fallback."""
    cfg = config if config is not None else WhackiestConfig.load()
    client = llm_client if llm_client is not None else LLMClient(cfg)
    fallback = heuristic_classify(analysis, hint=hint)

    sys_prompt, usr_prompt = _build_prompts(analysis, hint=hint)
    data = client.complete_json(sys_prompt, usr_prompt, timeout=cfg.hook_timeout_sec)
    if not data:
        return fallback

    primary = _parse_suggestion(data.get("primary"))
    if primary is None:
        return fallback

    alternatives: list[CommitSuggestion] = []
    seen_prefixes = {primary.prefix}
    raw_alts = data.get("alternatives")
    if isinstance(raw_alts, list):
        for entry in raw_alts:
            parsed_alt = _parse_suggestion(entry)
            if parsed_alt and parsed_alt.prefix not in seen_prefixes:
                seen_prefixes.add(parsed_alt.prefix)
                alternatives.append(parsed_alt)
            if len(alternatives) >= 2:
                break

    if not alternatives:
        for fb_alt in fallback.alternatives:
            if fb_alt.prefix not in seen_prefixes:
                seen_prefixes.add(fb_alt.prefix)
                alternatives.append(fb_alt)
            if len(alternatives) >= 2:
                break

    raw_multi = data.get("multi_category")
    multi_category = bool(raw_multi) if isinstance(raw_multi, bool) else analysis.multi_category
    raw_split = data.get("split_suggestion")
    split_suggestion = (
        raw_split.strip()
        if isinstance(raw_split, str) and raw_split.strip()
        else fallback.split_suggestion
    )

    return ClassificationResult(
        primary=primary,
        alternatives=tuple(alternatives),
        multi_category=multi_category,
        split_suggestion=split_suggestion,
        provider=client.last_provider,
    )


def _open_tty() -> tuple[IO[str], IO[str]] | None:
    if os.environ.get("WHACKIEST_NONINTERACTIVE", "").strip() == "1":
        return None
    if os.name == "nt":
        try:
            in_stream = open("CONIN$", encoding="utf-8", errors="replace")  # noqa: SIM115
            out_stream = open("CONOUT$", "w", encoding="utf-8", errors="replace")  # noqa: SIM115
            return in_stream, out_stream
        except OSError:
            return None
    try:
        tty_in = open("/dev/tty", encoding="utf-8", errors="replace")  # noqa: SIM115
        tty_out = open("/dev/tty", "w", encoding="utf-8", errors="replace")  # noqa: SIM115
        return tty_in, tty_out
    except OSError:
        return None


def _render_result(
    out_stream: IO[str],
    result: ClassificationResult,
    analysis: DiffAnalysis,
    *,
    original_message: str | None = None,
) -> None:
    out_stream.write("\n[wHACKiest Commit Classifier]\n")
    out_stream.write(
        f"Provider: {result.provider} | Staged: {len(analysis.files)} file(s) "
        f"(+{analysis.total_added}/-{analysis.total_deleted})\n"
    )
    if original_message:
        out_stream.write(f"Provided -m message: {original_message}\n")
    out_stream.write(
        f"Suggested: {result.primary.format_message()} "
        f"(confidence: {result.primary.confidence:.0%})\n"
    )
    if result.primary.reason:
        out_stream.write(f"Reason: {result.primary.reason}\n")

    if result.multi_category or result.primary.confidence < 0.75 or result.alternatives:
        if result.split_suggestion:
            out_stream.write(f"Note: {result.split_suggestion}\n")
        if result.alternatives:
            out_stream.write("Alternatives:\n")
            for idx, alt in enumerate(result.alternatives, start=1):
                out_stream.write(f"  [{idx}] {alt.format_message()}\n")

    out_stream.flush()


def interactive_review(
    result: ClassificationResult,
    analysis: DiffAnalysis,
    *,
    in_stream: IO[str],
    out_stream: IO[str],
    config: WhackiestConfig,
    llm_client: LLMClient | None = None,
    original_message: str | None = None,
) -> str | None:
    """Run interactive terminal loop; returns chosen commit message or None to abort."""
    current = result
    while True:
        _render_result(out_stream, current, analysis, original_message=original_message)
        options = "[a]pprove / [e]dit"
        if current.alternatives:
            options += f" / [1-{len(current.alternatives)}] switch"
        if original_message:
            options += " / [k]eep -m"
        options += " / [r]egenerate / [q]uit"
        out_stream.write(f"Action ({options}) [a]: ")
        out_stream.flush()

        raw_choice = in_stream.readline()
        if raw_choice == "":
            return current.primary.format_message()
        choice = raw_choice.strip().lower()

        if choice in {"", "a", "approve", "y", "yes"}:
            return current.primary.format_message()

        if choice in {"k", "keep"} and original_message:
            return original_message

        if choice in {"q", "quit", "abort"}:
            out_stream.write("Commit aborted by user.\n")
            out_stream.flush()
            return None

        if choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(current.alternatives):
                chosen = current.alternatives[idx]
                return chosen.format_message()
            out_stream.write("Invalid alternative number.\n")
            continue

        if choice in {"e", "edit"}:
            allowed = ", ".join(PREFIX_ORDER)
            out_stream.write(f"Valid prefixes: {allowed}\n")
            while True:
                out_stream.write("Enter `<prefix>: <description>` (or blank to cancel edit): ")
                out_stream.flush()
                edited = in_stream.readline()
                if edited == "":
                    break
                candidate = " ".join(edited.strip().splitlines()).strip()
                if not candidate:
                    break
                if COMMIT_MESSAGE_PATTERN.match(candidate):
                    return candidate
                out_stream.write(
                    "Invalid format. Must start with `<prefix>: <description>` using one of the 9 prefixes.\n"
                )
            continue

        if choice in {"r", "regen", "regenerate"}:
            out_stream.write("Optional hint (press Enter for none): ")
            out_stream.flush()
            hint_line = in_stream.readline().strip()
            current = classify_diff(
                analysis,
                config=config,
                llm_client=llm_client,
                hint=hint_line or None,
            )
            continue

        out_stream.write("Unrecognized option.\n")


def _write_commit_message(commit_msg_file: Path, message: str, comment_lines: list[str]) -> None:
    lines = [message, ""]
    lines.extend(comment_lines)
    content = "\n".join(lines).rstrip("\n") + "\n"
    commit_msg_file.write_text(content, encoding="utf-8")


def _extract_comment_lines(existing_text: str) -> list[str]:
    return [line for line in existing_text.splitlines() if line.startswith("#")]


def _first_non_comment_line(existing_text: str) -> str:
    for line in existing_text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return ""


def _resolve_repo_root(commit_msg_file: Path | None = None) -> Path:
    candidates = [Path.cwd()]
    if commit_msg_file is not None:
        resolved = commit_msg_file.resolve()
        for parent in resolved.parents:
            if parent.name != ".git":
                candidates.append(parent)
                break
    for cwd in candidates:
        proc = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return Path(proc.stdout.strip()).resolve()
    return Path.cwd().resolve()


def handle_prepare_commit_msg(
    commit_msg_file: Path,
    source: str | None = None,
    sha: str | None = None,
    *,
    repo_root: Path | None = None,
    config: WhackiestConfig | None = None,
    llm_client: LLMClient | None = None,
    tty_streams: tuple[IO[str], IO[str]] | None = None,
) -> int:
    """Process Git's prepare-commit-msg hook and return an exit status."""
    _ = sha
    clean_source = source.strip() if isinstance(source, str) and source.strip() else None
    if clean_source in {"merge", "squash", "commit"}:
        return 0

    existing_text = (
        commit_msg_file.read_text(encoding="utf-8", errors="replace")
        if commit_msg_file.is_file()
        else ""
    )
    first_line = _first_non_comment_line(existing_text)
    comment_lines = _extract_comment_lines(existing_text)

    if clean_source == "message" and first_line and COMMIT_MESSAGE_PATTERN.match(first_line):
        return 0

    root = repo_root if repo_root is not None else _resolve_repo_root(commit_msg_file)
    cfg = config if config is not None else WhackiestConfig.load(root)
    analysis = analyze_staged_diff(root, cfg)
    if not analysis.has_changes:
        return 0

    result = classify_diff(analysis, config=cfg, llm_client=llm_client)

    owned_streams: tuple[IO[str], IO[str]] | None = None
    streams = tty_streams
    if streams is None:
        owned_streams = _open_tty()
        streams = owned_streams

    try:
        if streams is not None:
            in_stream, out_stream = streams
            chosen = interactive_review(
                result,
                analysis,
                in_stream=in_stream,
                out_stream=out_stream,
                config=cfg,
                llm_client=llm_client,
                original_message=first_line if clean_source == "message" and first_line else None,
            )
            if chosen is None:
                return 1
            _write_commit_message(commit_msg_file, chosen, comment_lines)
            return 0

        # Non-interactive fallback: keep valid -m if provided, otherwise write suggestion + hints.
        if clean_source == "message" and first_line:
            return 0

        extra_comments = [
            f"# wHACKiest provider: {result.provider}",
            *(f"# wHACKiest alt: {alt.format_message()}" for alt in result.alternatives),
            *comment_lines,
        ]
        _write_commit_message(commit_msg_file, result.primary.format_message(), extra_comments)
        return 0
    finally:
        if owned_streams is not None:
            for stream in owned_streams:
                with contextlib.suppress(OSError):
                    stream.close()


def main(argv: list[str] | None = None) -> int:
    """CLI entry point invoked by the Git prepare-commit-msg hook."""
    parser = argparse.ArgumentParser(description="wHACKiest commit classifier")
    parser.add_argument("commit_msg_file", type=Path)
    parser.add_argument("source", nargs="?", default=None)
    parser.add_argument("sha", nargs="?", default=None)
    args = parser.parse_args(argv)
    return handle_prepare_commit_msg(args.commit_msg_file, args.source, args.sha)


if __name__ == "__main__":
    raise SystemExit(main())
