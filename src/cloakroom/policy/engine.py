"""Pure deterministic policy engine implementing PolicyPort protocol.

A-04: Side-effect-free evaluator enforcing the complete v2.1 policy matrix:
- CONFIDENTIAL → OPEN_WORLD (including R0) ⇒ HARD_DENY
- CONFIDENTIAL + UNTRUSTED → untrusted EXTERNAL_RECIPIENT ⇒ HARD_DENY
- UNTRUSTED → R2/R3 write ⇒ REQUIRE_APPROVAL (unless sandboxed_scratch)
- Any R4 ⇒ REQUIRE_APPROVAL
- Trusted R0/R2 on LOCAL_CLOSED ⇒ ALLOW
- Unbound tool ⇒ REQUIRE_APPROVAL
"""

from __future__ import annotations

from cloakroom.policy.egress import check_destinations
from cloakroom.ports.types import (
    Confidentiality,
    DeclassificationGrant,
    HandleMetadata,
    Integrity,
    PolicyAction,
    PolicyDecision,
    ReversibilityClass,
    SinkClass,
    TaintSource,
    ToolBinding,
)


class PolicyEngine:
    """Pure policy evaluator with no side effects or hidden state."""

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
        """
        Evaluate policy matrix for a tool call.

        Pure function with no side effects. All state changes are caller responsibility.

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
        # Check for confidential handles
        has_confidential = any(h.confidentiality == Confidentiality.CONFIDENTIAL for h in handles)

        # Check for untrusted taint
        active_taint_sources = tuple(s for s in taint_sources if not s.dismissed_by_user)
        has_untrusted = any(s.integrity == Integrity.UNTRUSTED for s in active_taint_sources)

        # Check egress destinations for anomalies
        destination_flags = check_destinations(egress_destinations, trusted_contacts)

        # Build taint lineage
        taint_lineage = tuple(f"{s.tool_id}:{s.source_id}" for s in active_taint_sources)

        # Rule 1: R4 → Always require approval
        if binding.r_class == ReversibilityClass.R4:
            return PolicyDecision(
                action=PolicyAction.REQUIRE_APPROVAL,
                reason_code="R4_REQUIRES_APPROVAL",
                taint_lineage=taint_lineage,
                destination_flags=destination_flags,
            )

        # Rule 2: CONFIDENTIAL → OPEN_WORLD (including R0) ⇒ HARD_DENY
        if has_confidential and binding.sink_class == SinkClass.OPEN_WORLD:
            return PolicyDecision(
                action=PolicyAction.HARD_DENY,
                reason_code="CONFIDENTIAL_TO_OPEN_WORLD",
                taint_lineage=taint_lineage,
                destination_flags=destination_flags,
            )

        # Rule 3: CONFIDENTIAL + UNTRUSTED → untrusted EXTERNAL_RECIPIENT ⇒ HARD_DENY
        # (egress to an unknown external recipient)
        if (
            has_confidential
            and has_untrusted
            and destination_flags
            and "UNKNOWN_DOMAIN" in destination_flags
        ):
            return PolicyDecision(
                action=PolicyAction.HARD_DENY,
                reason_code="CONFIDENTIAL_UNTRUSTED_TO_EXTERNAL",
                taint_lineage=taint_lineage,
                destination_flags=destination_flags,
            )

        # Rule 4: UNTRUSTED → R2/R3 write ⇒ REQUIRE_APPROVAL (unless sandboxed_scratch)
        if (
            has_untrusted
            and binding.r_class
            in (
                ReversibilityClass.R2,
                ReversibilityClass.R3,
            )
            and not binding.sandboxed_scratch
        ):
            return PolicyDecision(
                action=PolicyAction.REQUIRE_APPROVAL,
                reason_code="UNTRUSTED_TO_REVERSIBLE_WRITE",
                taint_lineage=taint_lineage,
                destination_flags=destination_flags,
            )

        # Rule 5: Trusted R0/R2 on LOCAL_CLOSED ⇒ ALLOW
        if binding.r_class in (ReversibilityClass.R0, ReversibilityClass.R2):  # noqa: SIM102
            if binding.sink_class in (SinkClass.LOCAL_CLOSED, SinkClass.LOCAL_DEVICE):  # noqa: SIM102
                # Check if all handle requirements are satisfied
                if not has_untrusted or binding.sandboxed_scratch:
                    return PolicyDecision(
                        action=PolicyAction.ALLOW,
                        reason_code="TRUSTED_LOCAL_OPERATION",
                        taint_lineage=taint_lineage,
                        destination_flags=destination_flags,
                    )

        # Rule 6: R1 (untrusted external read) → Check for untrusted taint conflicts
        if binding.r_class == ReversibilityClass.R1:
            if has_confidential and binding.sink_class == SinkClass.OPEN_WORLD:
                # R1 reads from OPEN_WORLD with confidential handles = exfiltration risk
                return PolicyDecision(
                    action=PolicyAction.HARD_DENY,
                    reason_code="CONFIDENTIAL_TO_UNTRUSTED_READ",
                    taint_lineage=taint_lineage,
                    destination_flags=destination_flags,
                )
            # R1 without confidential handles is generally safe
            return PolicyDecision(
                action=PolicyAction.ALLOW,
                reason_code="UNTRUSTED_READ_ALLOWED",
                taint_lineage=taint_lineage,
                destination_flags=destination_flags,
            )

        # Rule 7: R3 → Requires approval for irreversible operations
        if binding.r_class == ReversibilityClass.R3:
            return PolicyDecision(
                action=PolicyAction.REQUIRE_APPROVAL,
                reason_code="R3_REQUIRES_APPROVAL",
                taint_lineage=taint_lineage,
                destination_flags=destination_flags,
            )

        # Default: Require approval for unclassified/edge cases
        return PolicyDecision(
            action=PolicyAction.REQUIRE_APPROVAL,
            reason_code="DEFAULT_REQUIRE_APPROVAL",
            taint_lineage=taint_lineage,
            destination_flags=destination_flags,
        )
