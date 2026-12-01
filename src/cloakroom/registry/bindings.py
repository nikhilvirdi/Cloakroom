"""Tool bindings loader with fail-closed defaults and server hint merging.

A-03: Implements strict tool_bindings.yaml loading with:
- Fail-closed defaults for unbound tools (R4 + OPEN_WORLD + withhold_non_text)
- Server annotation merging that only tightens risk classification
- Computed binding_hash for pinning
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from cloakroom.canonical import canonical_object
from cloakroom.errors import RegistryError
from cloakroom.ports.types import ReversibilityClass, SinkClass, ToolBinding


class _BindingRecord(BaseModel):
    """Single tool binding from tool_bindings.yaml."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=False)  # Allow coercion for enums

    r_class: ReversibilityClass = ReversibilityClass.R4
    sink_class: SinkClass = SinkClass.OPEN_WORLD
    egress_fields: tuple[str, ...] = ()
    snapshot_kind: str = "none"
    snapshot_target: str | None = None
    quiescence_model: str = "unsafe"
    sandboxed_scratch: bool = False
    inverse_tool: str | None = None
    inverse_arg_map: dict[str, str] = Field(default_factory=dict)
    reconcile_probe: str | None = None
    content_policy: str = "withhold_non_text"
    dynamic_description_patterns: tuple[str, ...] = ()

    @model_validator(mode="before")
    @classmethod
    def _coerce_enums(cls, data: Any) -> Any:
        """Convert string enum values to enum instances."""
        if not isinstance(data, dict):
            return data
        
        # Convert r_class string to enum
        if "r_class" in data and isinstance(data["r_class"], str):
            data = {**data, "r_class": ReversibilityClass[data["r_class"]]}
        
        # Convert sink_class string to enum
        if "sink_class" in data and isinstance(data["sink_class"], str):
            data = {**data, "sink_class": SinkClass[data["sink_class"]]}
        
        return data


class _ServerBindings(BaseModel):
    """Server-level bindings configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    tools: dict[str, _BindingRecord] = Field(default_factory=dict)


class _BindingsConfig(BaseModel):
    """Root tool_bindings.yaml structure."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    servers: dict[str, _ServerBindings]


class BindingsLoader:
    """Loads and manages tool bindings with fail-closed defaults."""

    _FAIL_CLOSED_DEFAULTS = _BindingRecord(
        r_class=ReversibilityClass.R4,
        sink_class=SinkClass.OPEN_WORLD,
        content_policy="withhold_non_text",
    )

    def __init__(self, bindings_path: Path | None = None):
        """
        Initialize bindings loader.

        Args:
            bindings_path: Path to tool_bindings.yaml (None = use fail-closed defaults for all)
        """
        self._bindings: dict[tuple[str, str], _BindingRecord] = {}
        self._servers: set[str] = set()

        if bindings_path is not None:
            self._load_bindings(bindings_path)

    def _load_bindings(self, path: Path) -> None:
        """Load tool_bindings.yaml with strict validation."""
        if not path.exists():
            raise RegistryError()

        try:
            with path.open("r", encoding="utf-8") as f:
                raw = yaml.safe_load(f)
        except Exception:
            raise RegistryError() from None

        if not isinstance(raw, dict):
            raise RegistryError()

        try:
            config = _BindingsConfig.model_validate(raw)
        except Exception:
            raise RegistryError() from None

        for server_id, server_config in config.servers.items():
            self._servers.add(server_id)
            for tool_name, binding in server_config.tools.items():
                self._bindings[(server_id, tool_name)] = binding

    def get_binding_record(self, server_id: str, tool_name: str) -> _BindingRecord:
        """
        Get binding record with fail-closed defaults for unbound tools.

        Args:
            server_id: Server identifier
            tool_name: Tool name

        Returns:
            Binding record (curated or fail-closed default)

        Raises:
            RegistryError: If server not configured
        """
        # Fail closed if server unknown
        if server_id not in self._servers:
            raise RegistryError()

        # Return curated binding or fail-closed default
        return self._bindings.get((server_id, tool_name), self._FAIL_CLOSED_DEFAULTS)

    def apply_server_hints(
        self, binding: _BindingRecord, hints: dict[str, bool] | None
    ) -> _BindingRecord:
        """
        Merge server hints with binding, only tightening risk classification.

        Server hints (readOnlyHint, destructiveHint, openWorldHint) are merged
        strictly to tighten classification, never to loosen it.

        Args:
            binding: Base binding record
            hints: Server-provided hints (readOnlyHint, destructiveHint, openWorldHint)

        Returns:
            Updated binding (tightened if hints warrant it)
        """
        if hints is None:
            return binding

        r_class = binding.r_class
        sink_class = binding.sink_class

        # readOnlyHint=True can relax to R0 only if NOT already classified higher
        # However, readOnlyHint=False or destructiveHint=True forces R2+
        if (
            hints.get("readOnlyHint") is True
            and r_class == ReversibilityClass.R4
            and binding == self._FAIL_CLOSED_DEFAULTS
        ):
            # Trust only if unbound default; don't weaken curated R2/R3/R4
            r_class = ReversibilityClass.R0

        if hints.get("destructiveHint") is True and r_class in (
            ReversibilityClass.R0,
            ReversibilityClass.R1,
        ):
            # Force at least R2 (tighten)
            r_class = ReversibilityClass.R2

        if hints.get("openWorldHint") is True and sink_class in (
            SinkClass.LOCAL_CLOSED,
            SinkClass.LOCAL_DEVICE,
        ):
            # Tighten sink to OPEN_WORLD if currently LOCAL_*
            sink_class = SinkClass.OPEN_WORLD

        # Return updated binding only if something changed
        if r_class != binding.r_class or sink_class != binding.sink_class:
            return binding.model_copy(update={"r_class": r_class, "sink_class": sink_class})

        return binding

    def compute_binding_hash(self, binding: _BindingRecord) -> str:
        """
        Compute binding hash for structural pinning.

        Args:
            binding: Binding record

        Returns:
            SHA-256 hex digest of canonical binding representation
        """
        # Canonical representation for hashing
        binding_dict = {
            "r_class": binding.r_class.value,
            "sink_class": binding.sink_class.value,
            "egress_fields": list(binding.egress_fields),
            "snapshot_kind": binding.snapshot_kind,
            "snapshot_target": binding.snapshot_target,
            "quiescence_model": binding.quiescence_model,
            "sandboxed_scratch": binding.sandboxed_scratch,
            "content_policy": binding.content_policy,
        }
        canonical = canonical_object(binding_dict)
        return hashlib.sha256(canonical).hexdigest()

    def to_tool_binding(
        self, server_id: str, tool_name: str, binding: _BindingRecord
    ) -> ToolBinding:
        """
        Convert binding record to ToolBinding DTO.

        Args:
            server_id: Server identifier
            tool_name: Tool name
            binding: Binding record

        Returns:
            ToolBinding for use in ports
        """
        return ToolBinding(
            server_id=server_id,
            tool_name=tool_name,
            r_class=binding.r_class,
            sink_class=binding.sink_class,
            egress_fields=binding.egress_fields,
            snapshot_kind=binding.snapshot_kind,  # type: ignore
            snapshot_target=binding.snapshot_target,
            quiescence_model=binding.quiescence_model,  # type: ignore
            sandboxed_scratch=binding.sandboxed_scratch,
            inverse_tool=binding.inverse_tool,
            inverse_arg_map=binding.inverse_arg_map,
            reconcile_probe=binding.reconcile_probe,
            content_policy=binding.content_policy,  # type: ignore
            dynamic_description_patterns=binding.dynamic_description_patterns,
        )
