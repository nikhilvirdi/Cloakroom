"""Fenced-code-safe Markdown parser for non-destructive README updates."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*(`{3,}|~{3,})")
_PRESERVE_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"<!--\s*whackiest:preserve\s*-->", re.I)
_PRESERVE_CLOSE_RE: Final[re.Pattern[str]] = re.compile(r"<!--\s*/whackiest:preserve\s*-->", re.I)
_LOCAL_ASSET_RE: Final[re.Pattern[str]] = re.compile(
    r"!\[[^\]]*\]\((?!https?://)([^)]+\.(?:svg|png|jpg|jpeg|gif|webp))\)", re.I
)
_BADGE_RE: Final[re.Pattern[str]] = re.compile(
    r"(img\.shields\.io|/badge\.svg|actions/workflows/[^)]+/badge\.svg)", re.I
)

_PROTECTED_TITLE_KEYWORDS: Final[tuple[str, ...]] = (
    "license",
    "team",
    "contributor",
    "acknowledg",
    "credit",
    "demo",
    "screenshot",
    "benchmark",
    "evaluation result",
    "related work",
    "citation",
    "security and limitation",
)


@dataclass(frozen=True, slots=True)
class ReadmeSection:
    """One Markdown heading section in an existing README."""

    level: int
    title: str
    body: str
    raw: str
    protected: bool
    preserve_reason: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedReadme:
    """Structured representation of an existing README.md."""

    preamble: str
    title: str | None
    title_line: str | None
    sections: tuple[ReadmeSection, ...]
    local_assets: tuple[str, ...] = ()


def _detect_protected_reason(title: str, body: str) -> str | None:
    combined = f"{title}\n{body}"
    if _PRESERVE_OPEN_RE.search(combined) or _PRESERVE_CLOSE_RE.search(combined):
        return "explicit preserve marker"
    lower_title = title.strip().lower()
    for kw in _PROTECTED_TITLE_KEYWORDS:
        if kw in lower_title:
            return f"protected section ({kw})"
    if _LOCAL_ASSET_RE.search(body):
        return "contains local diagram/image"
    if _BADGE_RE.search(body):
        return "contains badges"
    return None


def extract_local_assets(markdown_text: str) -> tuple[str, ...]:
    """Return deduplicated local image/diagram paths referenced in markdown_text."""
    assets = [m.group(1).strip() for m in _LOCAL_ASSET_RE.finditer(markdown_text)]
    return tuple(dict.fromkeys(assets))


def parse_readme(text: str) -> ParsedReadme:
    """Parse README Markdown into preamble, top H1 title, and heading sections safely."""
    if not text.strip():
        return ParsedReadme(preamble="", title=None, title_line=None, sections=(), local_assets=())

    lines = text.splitlines()
    fence_char: str | None = None
    fence_len = 0
    in_preserve = False
    pending_preserve_lines: list[str] = []

    preamble_lines: list[str] = []
    title: str | None = None
    title_line: str | None = None
    raw_sections: list[tuple[int, str, list[str], bool]] = []

    current_level: int | None = None
    current_title: str | None = None
    current_lines: list[str] = []
    current_preserved = False

    for line in lines:
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            ch = marker[0]
            if fence_char is None:
                fence_char = ch
                fence_len = len(marker)
            elif fence_char == ch and len(marker) >= fence_len:
                fence_char = None
                fence_len = 0

        if fence_char is None:
            if _PRESERVE_OPEN_RE.search(line):
                in_preserve = True
                pending_preserve_lines.append(line)
                continue
            if _PRESERVE_CLOSE_RE.search(line):
                in_preserve = False
                if current_level is not None:
                    current_lines.append(line)
                else:
                    preamble_lines.append(line)
                continue

            heading_match = _HEADING_RE.match(line)
            if heading_match:
                level = len(heading_match.group(1))
                heading_text = heading_match.group(2).strip()
                if level == 1 and title is None and current_level is None:
                    title = heading_text
                    title_line = line
                    if pending_preserve_lines:
                        preamble_lines.extend(pending_preserve_lines)
                        pending_preserve_lines.clear()
                    continue
                if level <= 2:
                    if current_level is not None and current_title is not None:
                        raw_sections.append(
                            (current_level, current_title, current_lines, current_preserved)
                        )
                    elif current_lines:
                        preamble_lines.extend(current_lines)
                    current_level = level
                    current_title = heading_text
                    current_lines = []
                    current_preserved = in_preserve or bool(pending_preserve_lines)
                    if pending_preserve_lines:
                        # Keep opening preserve marker attached to this section if it preceded the heading.
                        current_lines.extend(pending_preserve_lines)
                        pending_preserve_lines.clear()
                    continue

        if pending_preserve_lines:
            if current_level is not None:
                current_lines.extend(pending_preserve_lines)
            else:
                preamble_lines.extend(pending_preserve_lines)
            pending_preserve_lines.clear()

        if current_level is None:
            preamble_lines.append(line)
        else:
            current_lines.append(line)

    if pending_preserve_lines:
        if current_level is not None:
            current_lines.extend(pending_preserve_lines)
        else:
            preamble_lines.extend(pending_preserve_lines)

    if current_level is not None and current_title is not None:
        raw_sections.append((current_level, current_title, current_lines, current_preserved))

    sections: list[ReadmeSection] = []
    for level, sec_title, body_lines, marked_preserved in raw_sections:
        leading_markers: list[str] = []
        content_lines: list[str] = []
        for idx, b_line in enumerate(body_lines):
            if idx == len(leading_markers) and _PRESERVE_OPEN_RE.search(b_line):
                leading_markers.append(b_line)
            else:
                content_lines.append(b_line)

        body = "\n".join(content_lines).strip()
        heading_prefix = "#" * level
        heading_and_body = (
            f"{heading_prefix} {sec_title}\n\n{body}".strip()
            if body
            else f"{heading_prefix} {sec_title}"
        )
        raw = (
            "\n".join([*leading_markers, heading_and_body]).strip()
            if leading_markers
            else heading_and_body
        )
        reason = (
            "explicit preserve marker"
            if marked_preserved
            else _detect_protected_reason(sec_title, body)
        )
        sections.append(
            ReadmeSection(
                level=level,
                title=sec_title,
                body=body,
                raw=raw,
                protected=reason is not None,
                preserve_reason=reason,
            )
        )

    preamble = "\n".join(preamble_lines).strip()
    return ParsedReadme(
        preamble=preamble,
        title=title,
        title_line=title_line,
        sections=tuple(sections),
        local_assets=extract_local_assets(text),
    )
