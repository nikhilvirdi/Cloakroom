"""Handle formatting helper for session-issued tokens."""

from __future__ import annotations


def format_handle(entity_type: str, sequence: int, suffix: str | None = None) -> str:
    """Format a session-issued handle token.

    Default format: `[TYPE_N]` (e.g., `[ACCT_1]`)
    With suffix: `[TYPE_N#suffix]` (e.g., `[ACCT_1#k3f]`)

    This helper isolates handle formatting behind a single function
    until Task C-03 executes Verification Task #4 to finalize the format.

    Args:
        entity_type: Entity type (e.g., "ACCT", "PERSON", "SECRET")
        sequence: Session-scoped sequence number
        suffix: Optional short suffix for disambiguation

    Returns:
        Formatted handle token
    """
    if suffix:
        return f"[{entity_type}_{sequence}#{suffix}]"
    return f"[{entity_type}_{sequence}]"
