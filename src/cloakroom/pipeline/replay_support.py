"""Composition for ``cloak replay``: ledger to cassette, and a cassette replayed against another.

The replay package imports no feature package. This module is where it is joined to the ledger
and to the user's configured protected values (the gazetteer), so the export's scanners know
what this user considers secret.
"""

from __future__ import annotations

from pathlib import Path

from cloakroom.cloak import Detector
from cloakroom.cloak import Gazetteer as GazetteerMatcher
from cloakroom.configuration import load_configuration
from cloakroom.configuration.models import Gazetteer
from cloakroom.configuration.paths import RuntimePaths
from cloakroom.errors import CloakroomError
from cloakroom.ledger import LedgerStore
from cloakroom.ports import WalEntry
from cloakroom.replay import (
    Cassette,
    CassetteError,
    RegressionReport,
    ReplayMode,
    SecretScanner,
    VirtualServer,
    default_scanners,
    export_cassette,
    write_cassette,
)

PAGE = 500  # the ledger's page ceiling


class ReplayCommandError(CloakroomError):
    """A replay command could not run. ``reason`` is operator-facing and secret-free."""

    message = "Replay failed."

    def __init__(self, reason: str = "") -> None:
        super().__init__()
        self.reason = reason or self.message


def protected_values(config_dir: Path | None) -> list[str]:
    """Strings the user told Cloakroom to protect: the gazetteer's names, addresses and values."""
    if config_dir is None:
        return []
    gazetteer: Gazetteer = load_configuration(config_dir=config_dir).gazetteer
    personal = gazetteer.personal_values
    values = [*personal.names, *personal.addresses, *(item.value for item in gazetteer.extra)]
    if personal.employer:
        values.append(personal.employer)
    for alias in gazetteer.aliases:
        values += [alias.canonical, *alias.variants]
    return values


class EngineScanner:
    """The cloak engine's own detectors and gazetteer, used as an export scanner.

    The built-in detectors find identifiers by shape and checksum (email, phone, PAN, IFSC,
    card and Aadhaar numbers, keys). The gazetteer finds the values the user listed, aliases
    included. Findings are reported by kind only. Placeholders such as ``[ACCT_1]`` are not
    identifiers and pass. The live vault is deliberately not consulted: an offline export has
    no business reading stored private values.
    """

    def __init__(self, gazetteer: GazetteerMatcher | None = None) -> None:
        self._detector = Detector()
        self._gazetteer = gazetteer

    def find(self, text: str) -> list[str]:
        kinds = {
            f"detector:{hit.entity_type}"
            for hit in self._detector.detect_all(text, should_mask=lambda _entity: True)
        }
        if self._gazetteer is not None:
            kinds |= {f"gazetteer:{span.entity_type}" for span in self._gazetteer.scan(text)}
        return sorted(kinds)


def scanners_for(config_dir: Path | None) -> tuple[SecretScanner, ...]:
    """Known protected strings, shape checks, and the engine's detectors and gazetteer."""
    gazetteer = None
    if config_dir is not None:
        gazetteer = GazetteerMatcher.from_config(
            load_configuration(config_dir=config_dir).gazetteer
        )
    return (*default_scanners(protected_values(config_dir)), EngineScanner(gazetteer))


def ledger_entries(ledger_db: Path) -> list[WalEntry]:
    """Every request's latest row, oldest first."""
    if not ledger_db.is_file():
        raise ReplayCommandError("No ledger exists there.")
    ledger = LedgerStore(ledger_db)
    entries: list[WalEntry] = []
    before: int | None = None
    while page := ledger.recent_entries(PAGE, before):
        entries += page
        before = min(entry.seq_no for entry in page)
    return sorted(entries, key=lambda entry: entry.seq_no)


def export_ledger(
    paths: RuntimePaths,
    out: Path,
    *,
    ledger_db: Path | None = None,
    config_dir: Path | None = None,
    name: str = "cassette",
) -> tuple[Path, int]:
    """Write a cloaked cassette from a ledger; returns the file and its entry count.

    Raises ``CassetteLeakError`` (nothing written) if any scanner flags any content.
    """
    entries = ledger_entries(ledger_db or paths.ledger_db)
    cassette = export_cassette(entries, {}, scanners_for(config_dir), name=name)
    try:
        write_cassette(cassette, out)
    except FileExistsError:
        raise ReplayCommandError("The output file already exists; choose a new name.") from None
    except OSError:
        raise ReplayCommandError("The cassette could not be written there.") from None
    return out, len(cassette.entries)


def load_cassette(path: Path) -> Cassette:
    try:
        return Cassette.from_json(path.read_text(encoding="utf-8"))
    except OSError:
        raise ReplayCommandError("The cassette could not be read.") from None
    except CassetteError:
        raise ReplayCommandError("That file is not a valid cassette.") from None


def replay_against(
    recorded: Path, against: Path, mode: ReplayMode, *, config_dir: Path | None = None
) -> RegressionReport:
    """Replay ``against``'s calls, in order, against the recording and report the difference."""
    server = VirtualServer(load_cassette(recorded), mode, scanners=scanners_for(config_dir))
    for entry in load_cassette(against).entries:
        server.call_tool(entry.tool_id, entry.arguments)
        if server.halted:
            break
    return server.report()


def regressed(report: RegressionReport) -> bool:
    """Whether the replayed run is worse than the recording."""
    if report.first_divergence_index is not None:
        return True
    return bool((report.unseen_calls or 0) > 0 or report.policy_violation_delta > 0)
