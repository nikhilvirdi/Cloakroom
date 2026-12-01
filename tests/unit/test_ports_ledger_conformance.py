"""The concrete ledger must satisfy every operation the frozen LedgerPort declares."""

from __future__ import annotations

from pathlib import Path

from cloakroom.ledger import LedgerStore
from cloakroom.ports import LedgerPort


def _port_methods() -> list[str]:
    return [name for name in dir(LedgerPort) if not name.startswith("_")]


def test_ledger_store_implements_every_port_method() -> None:
    missing = [name for name in _port_methods() if not callable(getattr(LedgerStore, name, None))]
    assert missing == []


def test_ledger_store_is_assignable_to_the_port(tmp_path: Path) -> None:
    port: LedgerPort = LedgerStore(tmp_path / "ledger.db")  # checked by mypy as well
    assert port.check_inflight_retry("no-session", 1) is None
