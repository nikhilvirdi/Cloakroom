"""Composition root: the nine-stage execution pipeline wired from the feature packages."""

from cloakroom.pipeline.compose import Composed, compose_pipeline
from cloakroom.pipeline.orchestrator import (
    ApprovalResolver,
    InMemoryApprovals,
    Pipeline,
    PipelineConfig,
)

__all__ = [
    "ApprovalResolver",
    "Composed",
    "InMemoryApprovals",
    "Pipeline",
    "PipelineConfig",
    "compose_pipeline",
]
