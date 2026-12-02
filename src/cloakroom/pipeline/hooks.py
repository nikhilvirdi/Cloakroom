"""Adapters that hand the Control Room the pipeline's operator surfaces.

The Control Room imports no sibling feature and never the pipeline. These small adapters live
here, in the composition root, and satisfy the Control Room's structural hook protocols.
"""

from __future__ import annotations

import re

from cloakroom.controlroom.hooks import CardContext, PinDrift
from cloakroom.pipeline.orchestrator import Pipeline
from cloakroom.ports import ApprovalChallenge, DeclassificationGrant, TaintSource
from cloakroom.vault.engine import VaultEngine

_HANDLE = re.compile(r"\[([A-Z_]+)_[0-9]+\]")


class PipelineTaintControl:
    """User-only taint controls over the pipeline's per-session trackers."""

    def __init__(self, pipeline: Pipeline) -> None:
        self._pipeline = pipeline

    def sessions(self) -> tuple[str, ...]:
        return self._pipeline.taint_sessions()

    def sources(self, session_id: str) -> tuple[TaintSource, ...]:
        return self._pipeline.taint_sources(session_id)

    def dismiss(self, session_id: str, source_id: str) -> None:
        self._pipeline.dismiss_taint(session_id, source_id)

    def reset_clean_context(self, session_id: str) -> None:
        self._pipeline.reset_clean_context(session_id)

    def grant(self, session_id: str, grant: DeclassificationGrant) -> None:
        self._pipeline.add_grant(session_id, grant)


class PipelinePinSource:
    def __init__(self, pipeline: Pipeline) -> None:
        self._pipeline = pipeline

    def drifts(self) -> tuple[PinDrift, ...]:
        return self._pipeline.pin_drifts()


class PipelineDecloaker:
    """The operator's local view: turn one handle back into the value the vault holds.

    Only the operator's Control Room calls this, for display on this machine. A ``SECRET``
    handle is refused here as well as in the Control Room, and a handle the vault no longer
    holds, or never issued to that session, gives ``None``, never a guess. The read is the
    vault's own session-scoped one, so a handle is only shown for the session that owns it.
    """

    def __init__(self, vault: VaultEngine) -> None:
        self._vault = vault

    def reveal(self, session_id: str, token: str) -> str | None:
        match = _HANDLE.fullmatch(token)
        if match is None or match.group(1) == "SECRET":
            return None
        try:
            return self._vault.reveal_issued(session_id, token)
        except Exception:
            return None


class PipelineRollbackNotifier:
    def __init__(self, pipeline: Pipeline) -> None:
        self._pipeline = pipeline

    def rollback(self, session_id: str, notice: str) -> None:
        self._pipeline.queue_rollback_notice(session_id, notice)


class LateCardContext:
    """Card context source created before the pipeline exists and bound to it afterwards."""

    def __init__(self) -> None:
        self._pipeline: Pipeline | None = None

    def bind(self, pipeline: Pipeline) -> None:
        self._pipeline = pipeline

    def context_for(self, challenge: ApprovalChallenge) -> CardContext:
        if self._pipeline is None:
            return CardContext()
        return self._pipeline.card_context(challenge)
