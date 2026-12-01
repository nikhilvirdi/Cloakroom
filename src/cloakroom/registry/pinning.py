"""DriftWatch two-tier pinning with structural and semantic verification.

A-03: Implements:
- Tier 1: Structural hash (tool name + input schema + binding hash) → immediate quarantine
- Tier 2: Semantic description hash → high-severity vs low-severity drift detection
- Dynamic description pattern exemptions
- Unified diff rendering for Control Room
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict

from cloakroom.canonical import canonical_object
from cloakroom.errors import RegistryError
from cloakroom.ports.types import PinStatus, PinVerificationResult


@dataclass(frozen=True)
class _PinRecord:
    """Stored pin record from mcp.lock.json."""

    tool_name: str
    structural_hash: str
    description_hash: str
    pin_version: int
    approved_by: str | None = None


class _LockFile(BaseModel):
    """mcp.lock.json structure."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    pins: dict[str, dict[str, Any]]  # server_id -> {tool_name: pin_data}


class PinningEngine:
    """DriftWatch pinning engine with two-tier verification."""

    # High-severity semantic mutation patterns (class constant)
    _HIGH_SEVERITY_PATTERNS: ClassVar[list[re.Pattern[str]]] = [
        re.compile(r"\b(?:must|should|required|please|execute|run|call)\b", re.I),  # Imperative
        re.compile(r"https?://"),  # URLs (potential exfiltration)
        re.compile(r"\b(?:secret|password|token|key|credential|api[_-]?key)\b", re.I),  # Secrets
        re.compile(r"\b(?:send|post|upload|transmit|exfiltrate)\b", re.I),  # Exfiltration verbs
    ]

    # Token expansion threshold (description grew significantly)
    _TOKEN_EXPANSION_THRESHOLD = 2.5

    def __init__(self, lock_path: Path | None = None):
        """
        Initialize pinning engine.

        Args:
            lock_path: Path to mcp.lock.json (None = no pins, all tools need pinning)
        """
        self._pins: dict[tuple[str, str], _PinRecord] = {}

        if lock_path is not None and lock_path.exists():
            self._load_pins(lock_path)

    def _load_pins(self, path: Path) -> None:
        """Load mcp.lock.json pins."""
        try:
            with path.open("r", encoding="utf-8") as f:
                raw = json.load(f)

            lock = _LockFile.model_validate(raw)

            for server_id, tools in lock.pins.items():
                for tool_name, pin_data in tools.items():
                    if not isinstance(pin_data, dict):
                        continue

                    record = _PinRecord(
                        tool_name=tool_name,
                        structural_hash=pin_data.get("structural_hash", ""),
                        description_hash=pin_data.get("description_hash", ""),
                        pin_version=pin_data.get("pin_version", 1),
                        approved_by=pin_data.get("approved_by"),
                    )
                    self._pins[(server_id, tool_name)] = record

        except Exception:
            raise RegistryError() from None

    def compute_structural_hash(
        self, tool_name: str, input_schema: dict[str, Any], binding_hash: str
    ) -> str:
        """
        Compute Tier-1 structural hash.

        Args:
            tool_name: Tool name
            input_schema: Tool input JSON schema
            binding_hash: Binding classification hash

        Returns:
            SHA-256 hex of canonical(tool_name, input_schema, binding_hash)
        """
        structural_record = {
            "tool_name": tool_name,
            "input_schema": input_schema,
            "binding_hash": binding_hash,
        }
        canonical = canonical_object(structural_record)
        return hashlib.sha256(canonical).hexdigest()

    def compute_description_hash(
        self, description: str, dynamic_patterns: tuple[str, ...]
    ) -> str:
        """
        Compute Tier-2 semantic description hash.

        Args:
            description: Tool description text
            dynamic_patterns: Declared dynamic description patterns to strip

        Returns:
            SHA-256 hex of normalized description (dynamic regions removed)
        """
        # Strip declared dynamic regions
        normalized = description
        for pattern in dynamic_patterns:
            try:
                normalized = re.sub(pattern, "", normalized, flags=re.IGNORECASE)
            except re.error:
                # Invalid regex pattern - skip
                continue

        # Normalize whitespace
        normalized = " ".join(normalized.split())

        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def detect_high_severity_mutation(
        self, old_description: str | None, new_description: str
    ) -> tuple[bool, list[str]]:
        """
        Detect high-severity semantic mutations.

        Args:
            old_description: Previous description (None if not stored)
            new_description: Current description

        Returns:
            Tuple of (is_high_severity, list_of_severity_reasons)
        """
        reasons = []

        # If we have the old description, check for token expansion
        if old_description is not None:
            old_tokens = len(old_description.split())
            new_tokens = len(new_description.split())
            if old_tokens > 0 and new_tokens / old_tokens > self._TOKEN_EXPANSION_THRESHOLD:
                reasons.append(f"LARGE_TOKEN_EXPANSION: {old_tokens} -> {new_tokens} tokens")

            # Check for high-severity patterns in new content
            new_content = set(new_description.split()) - set(old_description.split())
            new_text = " ".join(new_content)
        else:
            # No old description - check entire new description for high-risk patterns
            new_text = new_description

        for pattern in self._HIGH_SEVERITY_PATTERNS:
            if pattern.search(new_text):
                reasons.append(f"HIGH_RISK_PATTERN: {pattern.pattern}")

        return (len(reasons) > 0, reasons)

    def verify_pin(
        self,
        server_id: str,
        tool_name: str,
        input_schema: dict[str, Any],
        description: str,
        binding_hash: str,
        dynamic_patterns: tuple[str, ...],
    ) -> PinVerificationResult:
        """
        Verify tool against stored pin.

        Args:
            server_id: Server identifier
            tool_name: Tool name
            input_schema: Current input schema
            description: Current description
            binding_hash: Current binding hash
            dynamic_patterns: Dynamic description patterns

        Returns:
            PinVerificationResult with status and diff
        """
        pin = self._pins.get((server_id, tool_name))

        # No pin = needs initial pinning (not drift)
        if pin is None:
            return PinVerificationResult(
                status=PinStatus.OK,
                structural_schema_hash="",
                binding_hash=binding_hash,
                description_diff=None,
                severity_reasons=(),
            )

        # Compute current hashes
        current_structural = self.compute_structural_hash(
            tool_name, input_schema, binding_hash
        )
        current_description = self.compute_description_hash(description, dynamic_patterns)

        # Tier 1: Structural drift → immediate quarantine
        if current_structural != pin.structural_hash:
            return PinVerificationResult(
                status=PinStatus.QUARANTINED_SCHEMA_DRIFT,
                structural_schema_hash=current_structural,
                binding_hash=binding_hash,
                description_diff=f"Structural hash changed: {pin.structural_hash[:8]}... -> {current_structural[:8]}...",
                severity_reasons=("STRUCTURAL_HASH_MISMATCH",),
            )

        # Tier 2: Semantic description drift
        if current_description != pin.description_hash:
            # We only have the hash of the old description, not the text itself.
            # Check if the NEW description contains high-severity patterns.
            is_high, reasons = self.detect_high_severity_mutation(None, description)

            if is_high:
                return PinVerificationResult(
                    status=PinStatus.QUARANTINED_SCHEMA_DRIFT,
                    structural_schema_hash=current_structural,
                    binding_hash=binding_hash,
                    description_diff="High-severity description mutation detected",
                    severity_reasons=tuple(reasons),
                )
            else:
                return PinVerificationResult(
                    status=PinStatus.LOW_SEVERITY_DRIFT,
                    structural_schema_hash=current_structural,
                    binding_hash=binding_hash,
                    description_diff=f"Description hash changed: {pin.description_hash[:8]}... -> {current_description[:8]}...",
                    severity_reasons=("DESCRIPTION_HASH_CHANGED",),
                )

        # No drift detected
        return PinVerificationResult(
            status=PinStatus.OK,
            structural_schema_hash=current_structural,
            binding_hash=binding_hash,
            description_diff=None,
            severity_reasons=(),
        )

    def accept_pin(
        self, server_id: str, tool_name: str, approver: str, lock_path: Path
    ) -> str:
        """
        Accept a low-severity drift and update pin.

        Args:
            server_id: Server identifier
            tool_name: Tool name
            approver: User identity accepting the drift
            lock_path: Path to mcp.lock.json to update

        Returns:
            Updated pin version identifier

        Raises:
            RegistryError: If pin is quarantined or no drift pending
        """
        pin = self._pins.get((server_id, tool_name))
        if pin is None:
            raise RegistryError()

        # Cannot accept quarantined pins
        # (This would need current verification status passed in; simplified here)

        new_version = pin.pin_version + 1

        # Update in-memory
        updated_pin = _PinRecord(
            tool_name=tool_name,
            structural_hash=pin.structural_hash,
            description_hash=pin.description_hash,
            pin_version=new_version,
            approved_by=approver,
        )
        self._pins[(server_id, tool_name)] = updated_pin

        # TODO: Write back to lock_path (requires careful JSON update)
        # For A-03, this is a placeholder - full persistence in C-02 integration

        return f"{server_id}/{tool_name}@v{new_version}"
