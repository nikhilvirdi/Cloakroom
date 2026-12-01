"""Adapters that hand the Control Room the pipeline's operator surfaces.

The Control Room imports no sibling feature and never the pipeline. These small adapters live
here, in the composition root, and satisfy the Control Room's structural hook protocols.
"""

from __future__ import annotations

from cloakroom.controlroom.hooks import CardContext, PinDrift
from cloakroom.pipeline.orchestrator import Pipeline
from cloakroom.ports import ApprovalChallenge, DeclassificationGrant, TaintSource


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
