"""Tool discovery: lightweight BM25 search, placeholder-safe schemas, and the meta-tool façade."""

from cloakroom.discovery.bm25_index import (
    Bm25Index,
    CatalogMetrics,
    ToolDoc,
    approx_tokens,
    json_tokens,
    tokenize,
)
from cloakroom.discovery.facade import (
    DEFAULT_MAX_TOOLS,
    FACADE_THRESHOLD,
    MAX_TOOLS,
    META_TOOL_NAMES,
    Catalog,
    CatalogEntry,
    InvokeRequest,
    MetaToolFacade,
    clean_text,
    meta_tool_definitions,
)
from cloakroom.discovery.schema_rewriter import (
    DiscoveryError,
    RewrittenSchema,
    rewrite_for_host,
)

__all__ = [
    "DEFAULT_MAX_TOOLS",
    "FACADE_THRESHOLD",
    "MAX_TOOLS",
    "META_TOOL_NAMES",
    "Bm25Index",
    "Catalog",
    "CatalogEntry",
    "CatalogMetrics",
    "DiscoveryError",
    "InvokeRequest",
    "MetaToolFacade",
    "RewrittenSchema",
    "ToolDoc",
    "approx_tokens",
    "clean_text",
    "json_tokens",
    "meta_tool_definitions",
    "rewrite_for_host",
    "tokenize",
]
