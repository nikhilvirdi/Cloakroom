"""Registry engine implementing RegistryPort protocol.

A-03: Main entry point integrating bindings loader and pinning engine.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cloakroom.errors import RegistryError
from cloakroom.ports.types import PinVerificationResult, ToolBinding
from cloakroom.registry.bindings import BindingsLoader
from cloakroom.registry.pinning import PinningEngine


class Registry:
    """
    Tool bindings registry with DriftWatch pinning.

    Implements RegistryPort protocol for curated tool bindings and two-tier
    pin verification.
    """

    def __init__(
        self,
        bindings_path: Path | None = None,
        lock_path: Path | None = None,
    ):
        """
        Initialize registry.

        Args:
            bindings_path: Path to tool_bindings.yaml
            lock_path: Path to mcp.lock.json
        """
        self._loader = BindingsLoader(bindings_path)
        self._pinning = PinningEngine(lock_path)
        self._lock_path = lock_path

    def get_binding(self, server_id: str, tool_name: str) -> ToolBinding:
        """
        Retrieve tool binding with fail-closed defaults for unbound tools.

        Args:
            server_id: MCP server identifier
            tool_name: Tool name within server

        Returns:
            ToolBinding with curated or fail-closed default classification

        Raises:
            RegistryError: If server is not configured
        """
        try:
            binding_record = self._loader.get_binding_record(server_id, tool_name)
            return self._loader.to_tool_binding(server_id, tool_name, binding_record)
        except Exception:
            raise RegistryError() from None

    def get_binding_with_hints(
        self,
        server_id: str,
        tool_name: str,
        server_hints: dict[str, bool] | None = None,
    ) -> ToolBinding:
        """
        Retrieve tool binding and merge server hints (tightening only).

        Args:
            server_id: MCP server identifier
            tool_name: Tool name
            server_hints: Optional server capability hints

        Returns:
            ToolBinding with hints merged (risk only tightened)

        Raises:
            RegistryError: If server not configured
        """
        binding_record = self._loader.get_binding_record(server_id, tool_name)
        updated_record = self._loader.apply_server_hints(binding_record, server_hints)
        return self._loader.to_tool_binding(server_id, tool_name, updated_record)

    def verify_pin(
        self, server_id: str, tool_name: str, input_schema: dict[str, Any], description: str
    ) -> PinVerificationResult:
        """
        Verify tool definition against pinned structural and semantic hashes.

        Tier 1 (structural): Immediate quarantine on schema/binding hash change
        Tier 2 (semantic): Flag high-severity description mutations

        Args:
            server_id: MCP server identifier
            tool_name: Tool name
            input_schema: Current tool input schema
            description: Current tool description

        Returns:
            PinVerificationResult with status and diff information
        """
        try:
            # Get binding to compute binding hash
            binding_record = self._loader.get_binding_record(server_id, tool_name)
            binding_hash = self._loader.compute_binding_hash(binding_record)

            # Verify against pin
            result = self._pinning.verify_pin(
                server_id=server_id,
                tool_name=tool_name,
                input_schema=input_schema,
                description=description,
                binding_hash=binding_hash,
                dynamic_patterns=binding_record.dynamic_description_patterns,
            )

            return result

        except Exception:
            raise RegistryError() from None

    def accept_pin(self, server_id: str, tool_name: str, approver: str) -> str:
        """
        Accept a low-severity pin drift after human review.

        Args:
            server_id: MCP server identifier
            tool_name: Tool name
            approver: User identity accepting the drift

        Returns:
            Updated pin version identifier

        Raises:
            RegistryError: If pin is quarantined or no drift pending
        """
        if self._lock_path is None:
            raise RegistryError()

        try:
            return self._pinning.accept_pin(
                server_id=server_id,
                tool_name=tool_name,
                approver=approver,
                lock_path=self._lock_path,
            )
        except Exception:
            raise RegistryError() from None
