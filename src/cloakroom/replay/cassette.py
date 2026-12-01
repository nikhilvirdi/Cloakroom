"""The portable cassette: cloaked ledger entries plus tool schemas, as plain JSON."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from cloakroom.errors import CloakroomError

FORMAT = "cloakroom-cassette"
VERSION = 1


class CassetteError(CloakroomError):
    """A cassette is malformed or unsupported. The message never carries cassette content."""

    message = "The cassette is not valid."


def canonical(value: Any) -> str:
    """One stable text form of a JSON value, for equality and hashing."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


@dataclass(frozen=True, slots=True)
class CassetteEntry:
    """One recorded call. Arguments and result are the cloaked forms the ledger holds."""

    index: int
    seq_no: int
    tool_id: str
    status: str
    reversibility_class: str
    sink_class: str
    structural_schema_hash: str
    binding_hash: str
    hydrated_payload_hash: str | None
    taint_sources_in: tuple[str, ...]
    arguments: Any
    result: Any | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "seq_no": self.seq_no,
            "tool_id": self.tool_id,
            "status": self.status,
            "reversibility_class": self.reversibility_class,
            "sink_class": self.sink_class,
            "structural_schema_hash": self.structural_schema_hash,
            "binding_hash": self.binding_hash,
            "hydrated_payload_hash": self.hydrated_payload_hash,
            "taint_sources_in": list(self.taint_sources_in),
            "arguments": self.arguments,
            "result": self.result,
        }


@dataclass(frozen=True, slots=True)
class Cassette:
    name: str
    schemas: dict[str, Any] = field(default_factory=dict)
    entries: tuple[CassetteEntry, ...] = ()

    def to_json(self) -> str:
        document = {
            "format": FORMAT,
            "version": VERSION,
            "name": self.name,
            "schemas": self.schemas,
            "entries": [entry.to_dict() for entry in self.entries],
        }
        return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)

    @classmethod
    def from_json(cls, text: str) -> Cassette:
        try:
            document = json.loads(text)
            if (
                not isinstance(document, dict)
                or document.get("format") != FORMAT
                or document.get("version") != VERSION
                or not isinstance(document.get("name"), str)
                or not isinstance(document.get("schemas"), dict)
                or not isinstance(document.get("entries"), list)
            ):
                raise CassetteError() from None
            entries = tuple(_entry(index, raw) for index, raw in enumerate(document["entries"]))
        except (ValueError, KeyError, TypeError):
            raise CassetteError() from None
        return cls(document["name"], document["schemas"], entries)


def _entry(index: int, raw: object) -> CassetteEntry:
    if not isinstance(raw, dict) or raw.get("index") != index:
        raise CassetteError() from None
    strings = ("tool_id", "status", "reversibility_class", "sink_class")
    if not all(isinstance(raw[key], str) and raw[key] for key in strings):
        raise CassetteError() from None
    sources = raw["taint_sources_in"]
    if not isinstance(sources, list) or not all(isinstance(s, str) for s in sources):
        raise CassetteError() from None
    if type(raw["seq_no"]) is not int:
        raise CassetteError() from None
    return CassetteEntry(
        index,
        raw["seq_no"],
        raw["tool_id"],
        raw["status"],
        raw["reversibility_class"],
        raw["sink_class"],
        str(raw["structural_schema_hash"]),
        str(raw["binding_hash"]),
        raw["hydrated_payload_hash"],
        tuple(sources),
        raw["arguments"],
        raw["result"],
    )
