"""Policy port protocol for effect and taint-based authorization."""

from __future__ import annotations

from typing import Protocol

from cloakroom.ports.types import (
    DeclassificationGrant,
    HandleMetadata,
    PolicyDecision,
    TaintSource,
    ToolBinding,
)


class PolicyPort(Protocol):
    """Port for pure deterministic policy evaluation.

    PolicyPort is a pure, side-effect-free evaluator over immutable inputs.
    It NEVER mutates taint state or ledger; state changes are caller responsibility.
    """

    def decide(
        self,
        handles: tuple[HandleMetadata, ...],
        taint_sources: tuple[TaintSource, ...],
        grants: tuple[DeclassificationGrant, ...],
        binding: ToolBinding,
        egress_destinations: tuple[str, ...],
        trusted_contacts: frozenset[str],
        server_hints: dict[str, bool] | None = None,
    ) -> PolicyDecision:
        """Evaluate policy matrix for a tool call.

        Policy matrix enforces:
        - CONFIDENTIAL → OPEN_WORLD (including R0) ⇒ HARD_DENY
        - CONFIDENTIAL + UNTRUSTED → untrusted EXTERNAL_RECIPIENT ⇒ HARD_DENY
        - UNTRUSTED → R2/R3 write ⇒ REQUIRE_APPROVAL (unless sandboxed_scratch)
        - Any R4 ⇒ REQUIRE_APPROVAL
        - Trusted R0/R2 on LOCAL_CLOSED ⇒ ALLOW
        - Unbound tool ⇒ REQUIRE_APPROVAL

        Args:
            handles: Vault-issued handles in arguments
            taint_sources: Active taint sources for session
            grants: Active declassification grants
            binding: Tool binding classification
            egress_destinations: Extracted egress destinations
            trusted_contacts: User-promoted trusted contact addresses
            server_hints: Optional server capability hints

        Returns:
            PolicyDecision with action, reason code, and taint lineage
        """
        ...
