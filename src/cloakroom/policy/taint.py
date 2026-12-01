"""Per-session taint tracker with user-controlled dismissal and scoped grants.

A-04: Maintains per-source taint tracking, user-only reset, and TTL-checked
declassification grants. tx_begin NEVER resets taint (ledger responsibility).
"""

from __future__ import annotations

from datetime import UTC, datetime

from cloakroom.errors import PolicyError
from cloakroom.ports.types import DeclassificationGrant, Integrity, TaintSource


class TaintTracker:
    """Per-session taint tracker maintaining individual source records."""

    def __init__(self) -> None:
        """Initialize empty taint tracker."""
        self._sources: dict[str, TaintSource] = {}

    def add_source(self, source: TaintSource) -> None:
        """
        Add or update a taint source.

        Args:
            source: TaintSource to track
        """
        self._sources[source.source_id] = source

    def get_active_sources(self) -> tuple[TaintSource, ...]:
        """
        Get all active (non-dismissed) taint sources.

        Returns:
            Tuple of active TaintSource records
        """
        return tuple(s for s in self._sources.values() if not s.dismissed_by_user)

    def dismiss_source(self, source_id: str, user_confirmed: bool) -> None:
        """
        Dismiss a taint source (user action only).

        Args:
            source_id: Source identifier to dismiss
            user_confirmed: Must be True (guards against accidental API misuse)

        Raises:
            PolicyError: If user_confirmed is False or source not found
        """
        if not user_confirmed:
            raise PolicyError()

        if source_id not in self._sources:
            raise PolicyError()

        # Create new dismissed source (immutable record)
        old_source = self._sources[source_id]
        self._sources[source_id] = TaintSource(
            source_id=old_source.source_id,
            tool_id=old_source.tool_id,
            integrity=old_source.integrity,
            introduced_at=old_source.introduced_at,
            dismissed_by_user=True,
        )

    def reset_clean_context(self, user_confirmed: bool) -> None:
        """
        Reset to clean taint context (user action only).

        Args:
            user_confirmed: Must be True (guards against accidental API misuse)

        Raises:
            PolicyError: If user_confirmed is False
        """
        if not user_confirmed:
            raise PolicyError()

        self._sources.clear()

    def has_untrusted_taint(self) -> bool:
        """
        Check if session has any UNTRUSTED taint sources.

        Returns:
            True if any active source has UNTRUSTED integrity
        """
        return any(
            s.integrity == Integrity.UNTRUSTED
            for s in self._sources.values()
            if not s.dismissed_by_user
        )

    def has_confidential_taint(self) -> bool:
        """
        Check if session has any CONFIDENTIAL handles via taint lineage.

        Note: This checks taint sources; handle confidentiality is determined
        by HandleMetadata.integrity in the policy engine.

        Returns:
            True if any active source was marked confidential
        """
        # Taint sources track tool outputs, not handle classification
        # Confidential taint would come from LOCAL_VERIFIED tools
        return any(
            s.integrity == Integrity.LOCAL_VERIFIED
            for s in self._sources.values()
            if not s.dismissed_by_user
        )


def check_declassification_grant(
    grants: tuple[DeclassificationGrant, ...],
    target: str,
    scope: str,
    current_time: datetime | None = None,
) -> bool:
    """
    Check if a valid declassification grant exists for target.

    Args:
        grants: Active declassification grants
        target: Target resource identifier
        scope: Grant scope type
        current_time: Current time for TTL check (None = use UTC now)

    Returns:
        True if valid grant exists for target
    """
    if current_time is None:
        current_time = datetime.now(UTC)

    for grant in grants:
        # Check if grant matches target/scope and is not expired
        if (
            grant.target_value == target
            and grant.scope == scope
            and grant.expires_at > current_time
        ):
            return True

    return False
