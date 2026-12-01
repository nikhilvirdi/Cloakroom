"""Vault planning and restricted hydration boundaries."""

from __future__ import annotations

from typing import Protocol

from cloakroom.ports.execution import (
    ApprovalChallenge,
    DispatchAuthorization,
    PreparedCall,
    SnapshotAuthorization,
    SnapshotTarget,
    ToolRequest,
)
from cloakroom.ports.payload import CanonicalPayload
from cloakroom.ports.types import (
    Entity,
    HandleMetadata,
    HydratedPreview,
    PolicyAction,
    ToolBinding,
    VaultRevision,
)


class VaultAllocationPlan(Protocol):
    """Request-local predictions over one authenticated vault state."""

    @property
    def source_state(self) -> VaultRevision:
        """Return the authenticated generation and committed revision used for planning."""
        ...

    def mint_or_reuse(
        self,
        entity: Entity,
        value: str | int | bytes,
        *,
        measure: str | None = None,
        date_format: str | None = None,
        identity_scope: str | None = None,
    ) -> str:
        """Predict an exact handle without changing the vault or issuing the handle."""
        ...


class VaultPort(Protocol):
    """Session-scoped handle validation and atomic issuance."""

    def validate_session_handles(self, session_id: str, tokens: list[str]) -> list[HandleMetadata]:
        """Validate only session-issued handles. Unknown tokens fail uniformly."""
        ...

    def preview_mints(
        self, session_id: str, *, max_entries: int, max_bytes: int
    ) -> VaultAllocationPlan:
        """Open a bounded plan tied to this vault and session without durable writes."""
        ...

    def materialize(
        self, plan: VaultAllocationPlan, issued_handles: tuple[HandleMetadata, ...]
    ) -> VaultRevision:
        """Commit a verified plan once and make its handles visible to the issuing session.

        Check ownership, session, exact handle provenance and authenticated source
        state, including allocation floors, under the commit boundary. A stale,
        foreign or rejected plan issues nothing. A storage failure may leave
        burned reservations, but no partial mapping or issuance may be published.
        """
        ...


class RestrictedHydrationPort(Protocol):
    """Projections from the hydrator for trusted local approval and snapshot stages."""

    def prepare(
        self, request: ToolRequest, *, entry_id: str, policy_action: PolicyAction
    ) -> PreparedCall:
        """Validate scoped handles and hash exact canonical hydration in one vault revision."""
        ...

    def preview(self, challenge: ApprovalChallenge) -> HydratedPreview:
        """Return reverified, digest-bound text for an authenticated local pending review."""
        ...

    def resolve_snapshot_target(
        self, authorization: SnapshotAuthorization, binding: ToolBinding
    ) -> SnapshotTarget:
        """Resolve only the pinned R2 selector after the ledger's readiness check.

        Recheck the vault revision, payload hash and binding pin. Keep the
        locator private to the snapshot adapter and return no other arguments.
        """
        ...


class HydratorPort(Protocol):
    """Dispatch-only projection from the same hydrator that supplies local review."""

    def hydrate_verified(self, authorization: DispatchAuthorization) -> CanonicalPayload:
        """Revalidate handles, vault revision and digest after durable authorization.

        Return the exact canonical bytes bound to this call, or fail closed.
        The hydrator implementation holds decryption authority for both ports.
        """
        ...


class HydrationAuthority(Protocol):
    """Check trusted local projections against the current execution ledger."""

    def verify_preview(self, challenge: ApprovalChallenge) -> None: ...

    def verify_snapshot(self, authorization: SnapshotAuthorization) -> None: ...

    def verify_dispatch(self, authorization: DispatchAuthorization) -> None: ...
