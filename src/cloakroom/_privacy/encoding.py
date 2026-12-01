"""Shared framing and typed privacy inventory limits."""

import re
from typing import get_args

from cloakroom.ports.types import Entity

_MAX_VALUE_BYTES = 1_048_576
_MAX_INVENTORY_BYTES = 4 * _MAX_VALUE_BYTES
_MAX_ENTRIES = 10_000
_MAX_NUMBER = (1 << 63) - 1
_ENTITIES = frozenset(get_args(Entity))
_ANALYTICAL = frozenset({"AMOUNT", "DATE", "QUANTITY"})


def _frame(*fields: bytes) -> bytes:
    return b"".join(len(part).to_bytes(4, "big") + part for part in fields)


_HANDLE_TYPES = "|".join(
    r"MED[-_]ID" if entity == "MED_ID" else entity for entity in sorted(_ENTITIES)
)
_HANDLE_START = re.compile(
    rf"\[(?:\s*_*\s*(?i:{_HANDLE_TYPES})(?=[_\s\]]|[+-]?\d|$)|\s*_*\s*[^\W\d_][\w-]*_(?=[\s+-]*\d))"
)
_HANDLE_TOKEN = re.compile(r"\[([A-Z][A-Z_]+)_([1-9][0-9]{0,18})\]")
