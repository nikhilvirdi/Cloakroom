"""Deterministic three-way conflict report for a target that changed after the tool ran."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import unified_diff
from hashlib import sha256

_MAX_CHARS = 64 * 1024
_UNAVAILABLE = "(content not shown: binary, too large, or not retained)"


@dataclass(frozen=True, slots=True, repr=False)
class TargetConflict:
    """One target whose current state is neither what the tool left nor what was captured."""

    entry_id: str
    tool_id: str
    kind: str
    locator: str
    pre_checksum: str
    post_checksum: str
    current_checksum: str
    pre_text: str | None
    post_text: str | None
    current_text: str | None


def _section(title: str, before: str | None, after: str | None) -> list[str]:
    if before is None or after is None:
        return [f"--- {title}", _UNAVAILABLE]
    lines = list(
        unified_diff(
            before.splitlines(),
            after.splitlines(),
            fromfile="before",
            tofile="after",
            lineterm="",
        )
    )
    return [f"--- {title}", *(lines or ["(no textual difference)"])]


def build_conflict_diff(conflicts: list[TargetConflict]) -> str:
    """Render pre / post / current for every conflicting target without exposing raw paths."""
    out = ["CONFLICT_STALE_STATE: targets changed after the recorded action; nothing was restored."]
    for item in conflicts:
        label = sha256(item.locator.encode("utf-8")).hexdigest()[:12]
        out += [
            "",
            f"entry {item.entry_id} tool {item.tool_id} kind {item.kind} target#{label}",
            f"  pre     sha256:{item.pre_checksum}",
            f"  post    sha256:{item.post_checksum}",
            f"  current sha256:{item.current_checksum}",
            *_section("pre -> post (what the action changed)", item.pre_text, item.post_text),
            *_section("post -> current (what changed since)", item.post_text, item.current_text),
        ]
    text = "\n".join(out)
    if len(text) > _MAX_CHARS:
        text = text[:_MAX_CHARS] + "\n... (diff truncated)"
    return text
