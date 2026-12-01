"""Export cloaked ledger entries to a cassette, refusing if any raw secret is found in it.

The ledger already stores cloaked arguments and results. The export still re-checks every
content field before anything is written: a cassette is meant to be shared, so a single leak
fails the whole export. Scanners are injected; a scanner built on the cloak engine's tripwire
or gazetteer can be passed in by the composition root without this package importing it.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from cloakroom.errors import CloakroomError
from cloakroom.ports import WalEntry
from cloakroom.replay.cassette import Cassette, CassetteEntry


class CassetteLeakError(CloakroomError):
    """The export contained something that looks like a raw secret. Nothing was written.

    ``findings`` lists where and what kind, never the value.
    """

    message = "The export contained raw private data; nothing was written."

    def __init__(self, findings: Sequence[tuple[str, str]] = ()) -> None:
        super().__init__()
        self.findings = tuple(findings)


class SecretScanner(Protocol):
    """Returns the kinds of secret found in ``text`` (never the secret itself)."""

    def find(self, text: str) -> list[str]: ...


class LiteralScanner:
    """Flags any of a set of known protected strings (case-insensitive)."""

    def __init__(self, values: Iterable[str]) -> None:
        self._values = tuple(v.casefold() for v in values if v)

    def find(self, text: str) -> list[str]:
        folded = text.casefold()
        return ["literal"] if any(value in folded for value in self._values) else []


class EmailScanner:
    """Flags anything shaped like an email address."""

    _PATTERN = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")

    def find(self, text: str) -> list[str]:
        return ["email"] if self._PATTERN.search(text) else []


class DigitRunScanner:
    """Flags long digit runs (account numbers, phone numbers) of at least ``minimum`` digits."""

    def __init__(self, minimum: int = 9) -> None:
        self._pattern = re.compile(rf"(?<!\d)\d{{{minimum},}}(?!\d)")

    def find(self, text: str) -> list[str]:
        return ["digit-run"] if self._pattern.search(text) else []


def default_scanners(protected_values: Iterable[str] = ()) -> tuple[SecretScanner, ...]:
    """Known protected strings, email addresses, and long digit runs."""
    return (LiteralScanner(protected_values), EmailScanner(), DigitRunScanner())


def _scan(scanners: Sequence[SecretScanner], location: str, value: object) -> list[tuple[str, str]]:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return [(location, kind) for scanner in scanners for kind in scanner.find(text)]


def _json(text: str | None) -> Any | None:
    return None if text is None else json.loads(text)


def export_cassette(
    entries: Iterable[WalEntry],
    schemas: Mapping[str, Mapping[str, Any]],
    scanners: Sequence[SecretScanner],
    *,
    name: str = "cassette",
) -> Cassette:
    """Build a cassette from ledger entries (latest row per request, as ``recent_entries``).

    Raises ``CassetteLeakError`` if any scanner flags any argument, result, or schema.
    """
    if not scanners:
        raise ValueError("at least one scanner is required to assert a clean export")
    ordered = sorted(entries, key=lambda entry: entry.seq_no)
    exported: list[CassetteEntry] = []
    findings: list[tuple[str, str]] = []
    for index, wal in enumerate(ordered):
        arguments = _json(wal.cloaked_args_json)
        result = _json(wal.cloaked_result_json)
        findings += _scan(scanners, f"entries[{index}].arguments", arguments)
        findings += _scan(scanners, f"entries[{index}].result", result)
        exported.append(
            CassetteEntry(
                index,
                wal.seq_no,
                wal.tool_id,
                wal.status.value,
                wal.reversibility_class.value,
                wal.sink_class.value,
                wal.structural_schema_hash,
                wal.binding_hash,
                wal.hydrated_payload_hash,
                tuple(wal.taint_sources_in),
                arguments,
                result,
            )
        )
    plain_schemas = json.loads(json.dumps(schemas, sort_keys=True))
    for tool_id, schema in plain_schemas.items():
        findings += _scan(scanners, f"schemas[{tool_id}]", schema)
    cassette = Cassette(name, plain_schemas, tuple(exported))
    # Belt and braces: the content as it will actually be written, minus hashes.
    content = [(e.arguments, e.result) for e in cassette.entries]
    findings += _scan(scanners, "document", {"content": content, "schemas": cassette.schemas})
    if findings:
        raise CassetteLeakError(sorted(set(findings)))
    return cassette


def write_cassette(cassette: Cassette, path: Path) -> Path:
    """Write the cassette, never over an existing file."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(cassette.to_json())
    return path
