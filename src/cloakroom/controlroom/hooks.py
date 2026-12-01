"""Callbacks the Control Room consumes. The composition root (C-03) supplies the real ones.

Everything here is a structural ``Protocol`` over ``cloakroom.ports`` types, so the Control
Room imports no sibling feature and never sees vault key material or raw arguments.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from cloakroom.ports import (
    ApprovalChallenge,
    DeclassificationGrant,
    PinVerificationResult,
    TaintSource,
)


@dataclass(frozen=True, slots=True)
class CardContext:
    """Policy context shown on an approval card (computed by the kernel, not the browser)."""

    destination_flags: tuple[str, ...] = ()  # e.g. UNKNOWN_DOMAIN, HOMOGLYPH_WARNING
    destinations: tuple[str, ...] = ()
    taint_lineage: tuple[str, ...] = ()
    reason_code: str = ""


class CardContextSource(Protocol):
    def context_for(self, challenge: ApprovalChallenge) -> CardContext: ...


class TaintControl(Protocol):
    """User-only taint controls; the pipeline owns the per-session trackers."""

    def sessions(self) -> tuple[str, ...]: ...

    def sources(self, session_id: str) -> tuple[TaintSource, ...]: ...

    def dismiss(self, session_id: str, source_id: str) -> None: ...

    def reset_clean_context(self, session_id: str) -> None: ...

    def grant(self, session_id: str, grant: DeclassificationGrant) -> None: ...


@dataclass(frozen=True, slots=True)
class PinDrift:
    """A tool whose live definition no longer matches its pin."""

    server_id: str
    tool_name: str
    result: PinVerificationResult


class PinSource(Protocol):
    def drifts(self) -> tuple[PinDrift, ...]: ...


class Decloaker(Protocol):
    """Restore one handle for local display. Never called for ``SECRET`` handles."""

    def reveal(self, session_id: str, token: str) -> str | None: ...


class RollbackNotifier(Protocol):
    """Tell the affected host session what an operator undo reverted."""

    def rollback(self, session_id: str, notice: str) -> None: ...
