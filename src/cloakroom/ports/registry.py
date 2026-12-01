"""Registry port protocol for tool bindings and DriftWatch pinning."""

from __future__ import annotations

from typing import Any, Protocol

from cloakroom.ports.types import PinVerificationResult, ToolBinding


class RegistryPort(Protocol):
    """Port for curated tool bindings registry and DriftWatch pinning."""

    def get_binding(self, server_id: str, tool_name: str) -> ToolBinding:
        """Retrieve tool binding with fail-closed defaults for unbound tools.

        Args:
            server_id: MCP server identifier
            tool_name: Tool name within server

        Returns:
            ToolBinding with curated or fail-closed default classification

        Raises:
            RegistryError: If server is not configured
        """
        ...

    def verify_pin(
        self, server_id: str, tool_name: str, input_schema: dict[str, Any], description: str
    ) -> PinVerificationResult:
        """Verify tool definition against pinned structural and semantic hashes.

        Tier 1 (structural): Immediate quarantine on schema/binding hash change
        Tier 2 (semantic): Flag high-severity description mutations
        Hash the canonical JSON projection from ToolBinding.as_pin_record().

        Args:
            server_id: MCP server identifier
            tool_name: Tool name
            input_schema: Current tool input schema
            description: Current tool description

        Returns:
            PinVerificationResult with status and diff information
        """
        ...

    def accept_pin(self, server_id: str, tool_name: str, approver: str) -> str:
        """Accept a low-severity pin drift after human review.

        Args:
            server_id: MCP server identifier
            tool_name: Tool name
            approver: User identity accepting the drift

        Returns:
            Updated pin version identifier

        Raises:
            RegistryError: If pin is quarantined or no drift pending
        """
        ...
