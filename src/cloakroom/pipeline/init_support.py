"""Collaborators that let ``cloak init`` pin real tools without importing features itself."""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from cloakroom.gateway.client_pool import ClientPool, ServerSpec
from cloakroom.onboarding import PinHashes, ServerDefinition
from cloakroom.registry.bindings import BindingsLoader
from cloakroom.registry.pinning import PinningEngine

EMPTY_DOCUMENTS = {"privacy_policy.yaml": "{}\n", "gazetteer.yaml": "{}\n"}


class ClientPoolToolLister:
    """Start one server through the gateway client pool, read its tools, and stop it."""

    async def list_tools(self, server: ServerDefinition) -> list[dict[str, Any]]:
        spec = ServerSpec(
            server.command, server.args, env=dict(server.env), credentials=server.credentials
        )
        pool = ClientPool({server.server_id: spec})
        try:
            return await pool.list_tools(server.server_id)
        finally:
            await pool.shutdown()


class RegistryPinHasher:
    """Hash a tool exactly as the registry will verify it, given its final binding."""

    def __init__(self) -> None:
        self._engine = PinningEngine()

    def hash_tool(
        self, server_id: str, tool: Mapping[str, Any], binding: Mapping[str, Any]
    ) -> PinHashes:
        tools = {tool["name"]: dict(binding)} if binding else {}
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "bindings.yaml"
            path.write_text(
                yaml.safe_dump({"servers": {server_id: {"tools": tools}}}), encoding="utf-8"
            )
            loader = BindingsLoader(path)
            record = loader.get_binding_record(server_id, tool["name"])
            schema = tool.get("inputSchema")
            return PinHashes(
                self._engine.compute_structural_hash(
                    tool["name"],
                    schema if isinstance(schema, dict) else {},
                    loader.compute_binding_hash(record),
                ),
                self._engine.compute_description_hash(
                    str(tool.get("description") or ""), record.dynamic_description_patterns
                ),
                self._engine.normalize_description(
                    str(tool.get("description") or ""), record.dynamic_description_patterns
                ),
            )


def ensure_config_defaults(config_dir: Path) -> list[str]:
    """Create the configuration files the loader requires, empty, if they are missing."""
    config_dir.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    for name, content in EMPTY_DOCUMENTS.items():
        target = config_dir / name
        if not target.exists():
            target.write_text(content, encoding="utf-8")
            created.append(name)
    return created
