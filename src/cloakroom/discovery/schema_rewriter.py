"""Placeholder-safe JSON Schemas for host-facing tool cards.

A host model that is told a parameter must be ``format: email`` may refuse to put the stand-in
``[EMAIL_1]`` there. The rewriter produces a card schema that accepts stand-ins, and keeps the
untouched original so the *restored* value can still be checked against the real contract before
the downstream call. The rewritten schema never replaces the original for validation.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

# jsonschema ships no type stubs and dependencies are Dev C's to change (types-jsonschema);
# the imports are ignored narrowly here and the validator is typed as Any.
from jsonschema import FormatChecker  # type: ignore[import-untyped]
from jsonschema.exceptions import SchemaError  # type: ignore[import-untyped]
from jsonschema.validators import Draft202012Validator, validator_for  # type: ignore[import-untyped]

from cloakroom.errors import CloakroomError

HANDLE_PATTERN = r"^\[[A-Z_]+_[0-9]+\]$"
PLACEHOLDER_NOTE = (
    "A placeholder such as [EMAIL_1] is accepted here; pass it back exactly as written."
)

# Keywords a stand-in cannot satisfy. Real values are checked against the original instead.
STRIPPED_STRING_KEYWORDS = (
    "format",
    "pattern",
    "minLength",
    "maxLength",
    "contentEncoding",
    "contentMediaType",
    "contentSchema",
)
_NUMERIC = frozenset({"integer", "number"})
_SCHEMA_LISTS = ("anyOf", "oneOf", "allOf", "prefixItems")
_SCHEMA_MAPS = ("properties", "patternProperties", "$defs", "definitions", "dependentSchemas")
_SCHEMA_SINGLE = (
    "additionalProperties",
    "items",
    "contains",
    "if",
    "then",
    "else",
    "unevaluatedProperties",
    "unevaluatedItems",
)
MAX_DEPTH = 32
MAX_NODES = 5000
MAX_REPORTED_ERRORS = 20
_SAFE_SEGMENT = re.compile(r"[A-Za-z0-9_.-]{1,64}")


class DiscoveryError(CloakroomError):
    """A discovery or schema operation was refused. ``reason`` carries no private values."""

    message = "Discovery operation failed."

    def __init__(self, reason: str = "") -> None:
        super().__init__()
        self.reason = reason or self.message


@dataclass(frozen=True, slots=True)
class RewrittenSchema:
    """The card schema, the untouched original, and what was changed between them."""

    host: dict[str, Any]
    original: dict[str, Any]
    changes: tuple[str, ...]
    _validator: Any = field(repr=False, compare=False)

    def validate_restored(self, arguments: object) -> tuple[str, ...]:
        """Check restored arguments against the ORIGINAL schema; empty means valid.

        Each message names the location and the failed keyword only, never the value, so a
        failure can be shown to the host without disclosing what was restored.
        """
        failures: list[str] = []
        for error in self._validator.iter_errors(arguments):
            failures.append(f"{_pointer(error.absolute_path)}: {error.validator}")
        failures.sort()
        return tuple(failures[:MAX_REPORTED_ERRORS])


def _pointer(path: Iterable[Any]) -> str:
    parts = [
        str(part) if isinstance(part, int) or _SAFE_SEGMENT.fullmatch(str(part)) else "*"
        for part in path
    ]
    return "/" + "/".join(parts)


def _types(node: Mapping[str, Any]) -> list[str]:
    declared = node.get("type")
    if isinstance(declared, str):
        return [declared]
    if isinstance(declared, list):
        return [t for t in declared if isinstance(t, str)]
    return []


class _Rewriter:
    def __init__(self) -> None:
        self.changes: list[str] = []
        self.nodes = 0

    def rewrite(self, node: Any, path: str, depth: int) -> Any:
        self.nodes += 1
        if depth > MAX_DEPTH or self.nodes > MAX_NODES:
            raise DiscoveryError("The schema is too deeply nested or too large.")
        if not isinstance(node, dict):
            return copy.deepcopy(node)  # a boolean schema, or something we leave alone
        out: dict[str, Any] = dict(node)

        types = _types(out)
        touched = False
        if "string" in types or (not types and any(k in out for k in STRIPPED_STRING_KEYWORDS)):
            for keyword in STRIPPED_STRING_KEYWORDS:
                if keyword in out:
                    del out[keyword]
                    self.changes.append(f"{path}: removed {keyword}")
                    touched = True
        if _NUMERIC & set(types) and "enum" not in out and "const" not in out:
            # A masked amount or quantity reaches a numeric field as a stand-in string.
            out["type"] = [*types, "string"] if "string" not in types else types
            out["pattern"] = HANDLE_PATTERN
            self.changes.append(f"{path}: numeric field also accepts a placeholder")
            touched = True
        if touched:
            description = str(out.get("description", "")).strip()
            out["description"] = f"{description} {PLACEHOLDER_NOTE}".strip()

        for key in _SCHEMA_MAPS:
            if isinstance(out.get(key), dict):
                out[key] = {
                    name: self.rewrite(child, f"{path}/{key}/{_segment(name)}", depth + 1)
                    for name, child in out[key].items()
                }
        for key in _SCHEMA_LISTS:
            if isinstance(out.get(key), list):
                out[key] = [
                    self.rewrite(child, f"{path}/{key}/{index}", depth + 1)
                    for index, child in enumerate(out[key])
                ]
        for key in _SCHEMA_SINGLE:
            value = out.get(key)
            if isinstance(value, dict):
                out[key] = self.rewrite(value, f"{path}/{key}", depth + 1)
            elif key == "items" and isinstance(value, list):  # legacy tuple form
                out[key] = [
                    self.rewrite(child, f"{path}/items/{index}", depth + 1)
                    for index, child in enumerate(value)
                ]
        # `not`, `propertyNames`, enum, const, default, and examples are left exactly as given:
        # widening inside a negation would invert its meaning, and the rest are data.
        return out


def _segment(name: object) -> str:
    text = str(name)
    return text if _SAFE_SEGMENT.fullmatch(text) else "*"


def rewrite_for_host(schema: Mapping[str, Any]) -> RewrittenSchema:
    """Build the host-facing schema and a validator for the original.

    Raises ``DiscoveryError`` for a schema that is not valid JSON Schema, is not an object, or is
    too large to process safely; callers drop such a tool from the catalog.
    """
    if not isinstance(schema, Mapping):
        raise DiscoveryError("A tool schema must be an object.")
    original = copy.deepcopy(dict(schema))
    cls = validator_for(original, default=Draft202012Validator)
    try:
        cls.check_schema(original)
    except SchemaError:
        raise DiscoveryError("The tool schema is not valid JSON Schema.") from None
    rewriter = _Rewriter()
    host = rewriter.rewrite(original, "", 0)
    validator = cls(original, format_checker=FormatChecker())
    return RewrittenSchema(host, original, tuple(rewriter.changes), validator)
