"""The optional meta-tool façade for large catalogs: five tools instead of every downstream tool.

Above ``FACADE_THRESHOLD`` downstream tools the host sees only ``discover_tools``, ``invoke_tool``,
``inspect_status``, ``tx_begin`` and ``tx_undo``. Discovery returns ranked, placeholder-safe tool
cards. ``invoke_tool`` is a thin adapter: it resolves the catalog id and hands the call to the
pipeline's normal path (``server.tool`` plus the arguments), so every stage of the pipeline runs
exactly as it does in native passthrough. Nothing here executes a tool or decides policy.
"""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from cloakroom.discovery.bm25_index import (
    Bm25Index,
    CatalogMetrics,
    ToolDoc,
    json_tokens,
    tokenize,
)
from cloakroom.discovery.schema_rewriter import DiscoveryError, RewrittenSchema, rewrite_for_host
from cloakroom.errors import PolicyError, RegistryError
from cloakroom.ports import CanonicalPayload, RegistryPort, ReversibilityClass
from cloakroom.ports.payload import parse_lossless_json, render_lossless_json

FACADE_THRESHOLD = 20
DEFAULT_MAX_TOOLS = 6
MAX_TOOLS = 15
MAX_QUERY_CHARS = 500
MAX_DESCRIPTION_CHARS = 500
LOOKALIKE_THRESHOLD = 0.5
MAX_HINTS = 10

META_TOOL_NAMES = ("discover_tools", "invoke_tool", "inspect_status", "tx_begin", "tx_undo")
_PASSTHROUGH = frozenset({"inspect_status", "tx_begin", "tx_undo"})
_SERVER_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TOOL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f" + chr(0x2028) + chr(0x2029) + "]+")

_EFFECTS = {
    ReversibilityClass.R0: "read",
    ReversibilityClass.R1: "scratch",
    ReversibilityClass.R2: "local_write",
    ReversibilityClass.R3: "compensable",
    ReversibilityClass.R4: "irreversible",
}
UNCLASSIFIED = "approval_required"

NativeCall = Callable[[str, CanonicalPayload], Awaitable[dict[str, Any]]]


def clean_text(value: object, limit: int = MAX_DESCRIPTION_CHARS) -> str:
    """One bounded line of text. Downstream descriptions are untrusted, so they are flattened."""
    text = _CONTROL.sub(" ", value if isinstance(value, str) else "")
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def meta_tool_definitions() -> list[dict[str, Any]]:
    """The five host-visible tools. Their descriptions carry the usage rules."""
    return [
        {
            "name": "discover_tools",
            "description": (
                "Find the tools needed for a task. Call this first. Values such as [PERSON_1] are "
                "stand-ins for private data; pass them back exactly as written."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_tools": {
                        "type": "integer",
                        "default": DEFAULT_MAX_TOOLS,
                        "minimum": 1,
                        "maximum": MAX_TOOLS,
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
        {
            "name": "invoke_tool",
            "description": (
                "Run a tool found with discover_tools, by its tool_id. Arguments may contain "
                "stand-ins such as [EMAIL_1]; pass them back exactly as written. Actions that "
                "need approval wait for the user and report a pending status."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"tool_id": {"type": "string"}, "arguments": {"type": "object"}},
                "required": ["tool_id", "arguments"],
                "additionalProperties": False,
            },
        },
        {
            "name": "inspect_status",
            "description": "Report the status of an earlier call or approval by id.",
            "inputSchema": {
                "type": "object",
                "properties": {"id": {"type": "string"}},
                "required": ["id"],
                "additionalProperties": False,
            },
        },
        {
            "name": "tx_begin",
            "description": "Start a new transaction group for later undo. Taint is not reset.",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "tx_undo",
            "description": "Undo the committed local file and database writes of a transaction.",
            "inputSchema": {
                "type": "object",
                "properties": {"tx_id": {"type": "string"}},
                "additionalProperties": False,
            },
        },
    ]


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    """One downstream tool as the façade knows it."""

    tool_id: str
    server_id: str
    tool_name: str
    description: str
    schema: RewrittenSchema
    effect: str
    full_tokens: int  # what exposing the whole downstream definition would cost

    def card(self, note: str | None = None) -> dict[str, Any]:
        card: dict[str, Any] = {
            "tool_id": self.tool_id,
            "effect": self.effect,
            "description": self.description,
            "inputSchema": self.schema.host,
        }
        if note:
            card["note"] = note
        return card


@dataclass(frozen=True, slots=True)
class InvokeRequest:
    """``invoke_tool`` resolved into the pipeline's native call."""

    entry: CatalogEntry
    native_name: str
    arguments: CanonicalPayload


class Catalog:
    """Pinned downstream tools with rewritten schemas, a BM25 index, and look-alike notes."""

    def __init__(
        self,
        entries: Sequence[CatalogEntry],
        skipped: Mapping[str, str],
        relations: Mapping[str, Sequence[str]] | None = None,
    ) -> None:
        self.entries: dict[str, CatalogEntry] = {entry.tool_id: entry for entry in entries}
        self.skipped = dict(skipped)
        self.relations = {k: tuple(v) for k, v in (relations or {}).items()}
        docs = [
            ToolDoc(
                e.tool_id,
                e.tool_name,
                e.server_id,
                e.description,
                _parameter_text(e.schema.original),
            )
            for e in entries
        ]
        self.index = Bm25Index(docs)
        self._lookalikes = _lookalikes(entries)
        self.total_tokens = sum(e.full_tokens for e in entries)

    def __len__(self) -> int:
        return len(self.entries)

    @classmethod
    def build(
        cls,
        tools_by_server: Mapping[str, Sequence[Mapping[str, Any]]],
        *,
        registry: RegistryPort | None = None,
        excluded: Collection[tuple[str, str]] = (),
        relations: Mapping[str, Sequence[str]] | None = None,
    ) -> Catalog:
        """Index every usable tool. Quarantined, malformed, or unvalidatable tools are skipped.

        ``excluded`` holds (server_id, tool_name) pairs that failed pin verification; they never
        become discoverable. An unbound tool stays discoverable but is labelled approval-required.
        """
        entries: list[CatalogEntry] = []
        skipped: dict[str, str] = {}
        for server_id in sorted(tools_by_server):
            if not _SERVER_ID.fullmatch(server_id):
                skipped[server_id] = "unusable server id"
                continue
            for tool in tools_by_server[server_id]:
                name = tool.get("name")
                if not isinstance(name, str) or not _TOOL_NAME.fullmatch(name):
                    skipped[f"{server_id}.?"] = "unusable tool name"
                    continue
                tool_id = f"{server_id}.{name}"
                if (server_id, name) in excluded:
                    skipped[tool_id] = "quarantined"
                    continue
                if tool_id in {e.tool_id for e in entries}:
                    skipped[tool_id] = "duplicate name"
                    continue
                try:
                    schema = rewrite_for_host(_schema_of(tool))
                except DiscoveryError as error:
                    skipped[tool_id] = error.reason
                    continue
                description = clean_text(tool.get("description"))
                entries.append(
                    CatalogEntry(
                        tool_id,
                        server_id,
                        name,
                        description,
                        schema,
                        _effect(registry, server_id, name),
                        json_tokens(
                            {
                                "name": name,
                                "description": description,
                                "inputSchema": schema.original,
                            }
                        ),
                    )
                )
        return cls(entries, skipped, relations)

    def note_for(self, tool_id: str) -> str | None:
        return self._lookalikes.get(tool_id)

    def hints_for(self, tool_ids: Sequence[str]) -> list[str]:
        hints: list[str] = []
        for tool_id in tool_ids:
            for needed in self.relations.get(tool_id, ()):
                hint = f"{tool_id} usually needs {needed}"
                if needed in self.entries and hint not in hints:
                    hints.append(hint)
        return hints[:MAX_HINTS]


def _schema_of(tool: Mapping[str, Any]) -> Mapping[str, Any]:
    schema = tool.get("inputSchema")
    return schema if isinstance(schema, Mapping) else {"type": "object"}


def _effect(registry: RegistryPort | None, server_id: str, name: str) -> str:
    if registry is None:
        return UNCLASSIFIED
    try:
        return _EFFECTS.get(registry.get_binding(server_id, name).r_class, UNCLASSIFIED)
    except RegistryError:
        return UNCLASSIFIED


def _parameter_text(schema: Mapping[str, Any]) -> dict[str, str]:
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        return {}
    return {
        str(key): clean_text(
            value.get("description", "") if isinstance(value, Mapping) else "", 200
        )
        for key, value in properties.items()
    }


def _lookalikes(entries: Sequence[CatalogEntry]) -> dict[str, str]:
    """Tools whose names and descriptions overlap heavily get a short disambiguation note."""
    tokens = {e.tool_id: set(tokenize(f"{e.tool_name} {e.description}")) for e in entries}
    notes: dict[str, str] = {}
    for entry in entries:
        mine = tokens[entry.tool_id]
        best: tuple[float, str] = (0.0, "")
        for other in entries:
            theirs = tokens[other.tool_id]
            if other.tool_id == entry.tool_id or not mine or not theirs:
                continue
            overlap = len(mine & theirs) / len(mine | theirs)
            if overlap > best[0] or (overlap == best[0] and other.tool_id < best[1]):
                best = (overlap, other.tool_id)
        if best[0] >= LOOKALIKE_THRESHOLD:
            other = next(e for e in entries if e.tool_id == best[1])
            notes[entry.tool_id] = (
                f"Similar to {other.tool_id} ({other.effect}); check the effect before choosing."
            )
    return notes


class MetaToolFacade:
    """Five meta-tools over a catalog; `dispatch` is the only entry the pipeline needs."""

    def __init__(self, catalog: Catalog, *, threshold: int = FACADE_THRESHOLD) -> None:
        self.catalog = catalog
        self.threshold = threshold

    @property
    def active(self) -> bool:
        """Use the façade only for catalogs larger than the threshold."""
        return len(self.catalog) > self.threshold

    def tool_definitions(self) -> list[dict[str, Any]]:
        return meta_tool_definitions()

    # -- discover_tools -------------------------------------------------------------------------

    def discover(self, query: object, max_tools: object = DEFAULT_MAX_TOOLS) -> dict[str, Any]:
        """Rank the catalog for a task and return placeholder-safe cards. Executes nothing."""
        if not isinstance(query, str) or not query.strip() or len(query) > MAX_QUERY_CHARS:
            raise DiscoveryError("The query must be 1 to 500 characters.")
        if type(max_tools) is not int or not 1 <= max_tools <= MAX_TOOLS:
            raise DiscoveryError("max_tools must be an integer from 1 to 15.")
        ranked = self.catalog.index.search(query, max_tools)
        ids = [tool_id for tool_id, _ in ranked]
        cards = [self.catalog.entries[i].card(self.catalog.note_for(i)) for i in ids]
        response: dict[str, Any] = {
            "tools": cards,
            "hints": self.catalog.hints_for(ids),
            "catalog": {"exposed": len(cards), "total": len(self.catalog)},
        }
        metrics = CatalogMetrics(
            len(self.catalog),
            len(cards),
            self.catalog.total_tokens,
            sum(json_tokens(card) for card in cards),
        )
        response["catalog"]["tokens"] = {
            "catalog": metrics.total_tokens,
            "exposed": metrics.exposed_tokens,
            "approximate": True,
        }
        return response

    # -- invoke_tool ----------------------------------------------------------------------------

    def resolve_invoke(self, arguments: CanonicalPayload) -> InvokeRequest:
        """Turn ``invoke_tool`` arguments into the pipeline's native call, numbers untouched."""
        try:
            outer = parse_lossless_json(arguments.as_bytes())
        except PolicyError:
            raise DiscoveryError("invoke_tool arguments are not valid.") from None
        if not isinstance(outer, dict) or set(outer) != {"tool_id", "arguments"}:
            raise DiscoveryError("invoke_tool needs exactly tool_id and arguments.")
        tool_id, inner = outer["tool_id"], outer["arguments"]
        if not isinstance(tool_id, str) or tool_id not in self.catalog.entries:
            raise DiscoveryError("Unknown tool_id; use discover_tools to find tools.")
        if not isinstance(inner, dict):
            raise DiscoveryError("arguments must be an object.")
        try:
            payload = CanonicalPayload(render_lossless_json(inner))
        except PolicyError:
            raise DiscoveryError("The arguments cannot be represented exactly.") from None
        entry = self.catalog.entries[tool_id]
        return InvokeRequest(entry, tool_id, payload)

    def validate_restored(self, tool_id: str, restored: object) -> tuple[str, ...]:
        """Check restored (hydrated) arguments against the tool's ORIGINAL schema.

        Run this after restoration and before dispatch. The messages name locations and failed
        keywords only, so they can be shown to the host without revealing restored values.
        """
        entry = self.catalog.entries.get(tool_id)
        if entry is None:
            raise DiscoveryError("Unknown tool_id.")
        return entry.schema.validate_restored(restored)

    # -- the pipeline-facing adapter --------------------------------------------------------------

    async def dispatch(
        self, name: str, arguments: CanonicalPayload, native: NativeCall
    ) -> dict[str, Any]:
        """Route one host tool call. ``native`` is the pipeline's own call path."""
        if name == "discover_tools":
            try:
                body = json.loads(arguments.as_bytes())
            except ValueError:
                raise DiscoveryError("discover_tools arguments are not valid.") from None
            if not isinstance(body, dict) or set(body) - {"query", "max_tools"}:
                raise DiscoveryError("discover_tools takes query and max_tools only.")
            found = self.discover(body.get("query"), body.get("max_tools", DEFAULT_MAX_TOOLS))
            return {
                "content": [{"type": "text", "text": json.dumps(found, separators=(",", ":"))}],
                "structuredContent": found,
                "isError": False,
            }
        if name == "invoke_tool":
            request = self.resolve_invoke(arguments)
            return await native(request.native_name, request.arguments)
        if name in _PASSTHROUGH:
            return await native(name, arguments)
        raise DiscoveryError("Unknown tool; this gateway offers only its meta-tools.")


__all__ = [
    "DEFAULT_MAX_TOOLS",
    "FACADE_THRESHOLD",
    "MAX_TOOLS",
    "META_TOOL_NAMES",
    "Catalog",
    "CatalogEntry",
    "InvokeRequest",
    "MetaToolFacade",
    "clean_text",
    "meta_tool_definitions",
]
