"""In-memory BM25 search over pinned tool metadata. Pure Python lexical ranking with no embedding model.

The index only ranks. It never decides what may run: policy, pins, and approval do that. Search
text comes from downstream servers, so it is treated as data and only ever tokenized.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from rank_bm25 import BM25Okapi  # type: ignore[import-untyped]

_WORD = re.compile(r"[A-Za-z0-9]+")
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_TOKEN = re.compile(r"\w+|[^\w\s]")
_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "with",
        "your",
        "you",
    ]
)
MAX_QUERY_TOKENS = 64


def tokenize(text: str) -> list[str]:
    """Lowercase word tokens, split on camelCase, snake_case, and punctuation.

    A trailing plural ``s`` is dropped so "payments" finds "payment" (a deliberately small
    stand-in for stemming, so results stay predictable).
    """
    tokens: list[str] = []
    for chunk in _WORD.findall(_CAMEL.sub(" ", text)):
        word = chunk.lower()
        if word in _STOPWORDS:
            continue
        if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
            word = word[:-1]
        tokens.append(word)
    return tokens


def approx_tokens(text: str) -> int:
    """Approximate size in model tokens with a stand-in tokenizer (words and punctuation).

    It is not the assistant's own tokenizer, so counts are comparisons, not billing figures.
    """
    return len(_TOKEN.findall(text))


def json_tokens(value: object) -> int:
    return approx_tokens(json.dumps(value, separators=(",", ":"), sort_keys=True, default=str))


@dataclass(frozen=True, slots=True)
class ToolDoc:
    """What the index knows about one pinned tool."""

    tool_id: str
    name: str
    server_id: str
    description: str
    parameters: Mapping[str, str]  # parameter name -> its description


def _index_text(doc: ToolDoc) -> list[str]:
    name = tokenize(doc.name)
    # The tool's own name counts double: it is the strongest signal of what it does.
    return [
        *name,
        *name,
        *tokenize(doc.server_id),
        *tokenize(doc.description),
        *(token for key, text in doc.parameters.items() for token in tokenize(f"{key} {text}")),
    ]


@dataclass(frozen=True, slots=True)
class CatalogMetrics:
    """Catalog size, and what a response exposed, in tools and approximate tokens."""

    total_tools: int
    exposed_tools: int
    total_tokens: int
    exposed_tokens: int


class Bm25Index:
    """Okapi BM25 over a fixed set of tools; rebuilt whenever the pinned catalog changes."""

    def __init__(self, docs: Sequence[ToolDoc]) -> None:
        self._ids = [doc.tool_id for doc in docs]
        self._tokens = [_index_text(doc) for doc in docs]
        self._bm25 = BM25Okapi(self._tokens) if any(self._tokens) else None

    def __len__(self) -> int:
        return len(self._ids)

    def search(self, query: str, limit: int) -> list[tuple[str, float]]:
        """Best matches first; equal scores order by tool id so results are deterministic."""
        terms = tokenize(query)[:MAX_QUERY_TOKENS]
        if not terms or self._bm25 is None or limit < 1:
            return []
        scores = [float(s) for s in self._bm25.get_scores(terms)]
        if max(scores, default=0.0) <= 0.0:
            # Tiny catalogs give BM25 non-positive idf; fall back to plain term overlap.
            wanted = set(terms)
            scores = [float(len(wanted & set(tokens))) for tokens in self._tokens]
        ranked = sorted(
            (
                (tool_id, score)
                for tool_id, score in zip(self._ids, scores, strict=True)
                if score > 0
            ),
            key=lambda item: (-item[1], item[0]),
        )
        return ranked[:limit]
