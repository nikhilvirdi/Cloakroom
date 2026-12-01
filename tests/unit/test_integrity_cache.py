"""Cached integrity checks (docs/DECISIONS.md, "Cached integrity checks").

What is cached must stay cheap, and what the cache could hide must be exactly what the ADR says:
an edit to an *older* row that leaves the newest entry and the commit alone, in a process that
holds the store open, is seen at the next full verification and not before.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from harness.isolation import isolated_profile

from cloakroom.errors import LedgerError, VaultError
from cloakroom.ledger import LedgerStore, signing
from cloakroom.ledger import store as ledger_store
from cloakroom.vault import storage
from cloakroom.vault.engine import VaultEngine
from cloakroom.vault.storage import VaultStorage

# -- ledger -----------------------------------------------------------------------------------------


@pytest.fixture
def ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> LedgerStore:
    monkeypatch.setattr(signing, "_SIGNING_KEY", Ed25519PrivateKey.generate())
    return LedgerStore(tmp_path / "ledger.db")


def draft() -> dict[str, Any]:
    return {
        "session_id": "s",
        "tx_id": uuid4().hex,
        "jsonrpc_req_id": str(uuid4()),
        "traceparent": "00-" + uuid4().hex + "-" + uuid4().hex[:16] + "-01",
        "tool_id": "server.tool",
        "structural_schema_hash": "a" * 64,
        "binding_hash": "b" * 64,
        "reversibility_class": "R2",
        "sink_class": "LOCAL_CLOSED",
        "cloaked_args_json": "{}",
        "status": "AWAITING_APPROVAL",
    }


def fill(ledger: LedgerStore, count: int) -> None:
    for _ in range(count):
        ledger.append_transition(draft())


def raw(ledger: LedgerStore, *statements: tuple[str, tuple[Any, ...]]) -> None:
    """Edit the database behind the store's back, as an attacker with file access would."""
    with closing(sqlite3.connect(ledger._db_path)) as conn, conn:
        for trigger in ("update", "delete", "replace"):
            conn.execute(f"DROP TRIGGER IF EXISTS reject_wal_entries_{trigger}")
        for sql, parameters in statements:
            conn.execute(sql, parameters)


def touch(ledger: LedgerStore) -> None:
    """Any transaction runs the chain check."""
    ledger.recent_entries(5)


def test_later_transactions_verify_only_what_was_appended(
    ledger: LedgerStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill(ledger, 20)
    touch(ledger)
    lengths: list[int] = []
    real = signing.verify_chain

    def counting(entries: list[dict[str, Any]], **kwargs: Any) -> tuple[bool, str | None]:
        lengths.append(len(entries))
        return real(entries, **kwargs)

    monkeypatch.setattr(ledger_store, "_verify_chain", counting)
    for _ in range(10):
        ledger.append_transition(draft())
        touch(ledger)
    assert lengths, "the chain is still being checked"
    assert max(lengths) <= 2, f"never the whole chain again: {lengths}"


def test_an_edit_to_the_newest_entry_is_caught_at_once(ledger: LedgerStore) -> None:
    fill(ledger, 5)
    touch(ledger)
    raw(ledger, ("UPDATE wal_entries SET cloaked_args_json = '{\"x\":1}' WHERE seq_no = 5", ()))
    with pytest.raises(LedgerError):
        touch(ledger)


@pytest.mark.parametrize("seq", [5, 3, 1])
def test_deleting_an_entry_is_caught_at_once(ledger: LedgerStore, seq: int) -> None:
    fill(ledger, 5)
    touch(ledger)
    raw(ledger, ("DELETE FROM wal_entries WHERE seq_no = ?", (seq,)))
    with pytest.raises(LedgerError):
        touch(ledger)


def test_a_forged_appended_entry_is_caught_at_once(ledger: LedgerStore) -> None:
    fill(ledger, 3)
    touch(ledger)
    with closing(sqlite3.connect(ledger._db_path)) as conn:
        conn.row_factory = sqlite3.Row
        row = dict(conn.execute("SELECT * FROM wal_entries WHERE seq_no = 3").fetchone())
    row["seq_no"], row["entry_id"] = 4, uuid4().hex
    row["entry_signature"] = b"\x00" * 64
    columns = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    raw(ledger, (f"INSERT INTO wal_entries ({columns}) VALUES ({marks})", tuple(row.values())))
    with pytest.raises(LedgerError):
        touch(ledger)


def test_an_entry_appended_by_another_store_is_verified_and_accepted(
    ledger: LedgerStore,
) -> None:
    fill(ledger, 3)
    touch(ledger)
    other = LedgerStore(ledger._db_path)
    fill(other, 2)
    assert len(ledger.recent_entries(10)) == 5


def test_an_edit_to_an_older_entry_is_seen_at_the_next_full_verification_not_before(
    ledger: LedgerStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    fill(ledger, 6)
    touch(ledger)
    raw(ledger, ("UPDATE wal_entries SET cloaked_args_json = '{\"x\":1}' WHERE seq_no = 2", ()))

    touch(ledger)  # the documented window: newest entry and contiguity are unchanged
    assert ledger.verify_chain()[0] is False, "an explicit verification always sees it"
    with pytest.raises(LedgerError):
        touch(LedgerStore(ledger._db_path))  # and so does any newly opened store

    monkeypatch.setattr(ledger_store, "FULL_VERIFY_SECONDS", 0.0)
    with pytest.raises(LedgerError):
        touch(ledger)  # and so does this one once its full-verification interval has passed


# -- vault ------------------------------------------------------------------------------------------


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    with isolated_profile(tmp_path, monkeypatch) as root:
        yield root


def tamper_vault(profile: Path, statement: str) -> None:
    with closing(sqlite3.connect(profile / "vault" / "vault.db")) as conn, conn:
        conn.execute(statement)


def count_scans(monkeypatch: pytest.MonkeyPatch) -> Callable[[], int]:
    scans = [0]
    real = storage._check_inventory

    def counting(*args: Any, **kwargs: Any) -> None:
        scans[0] += 1
        real(*args, **kwargs)

    monkeypatch.setattr(storage, "_check_inventory", counting)
    return lambda: scans[0]


def test_vault_operations_do_not_rescan_the_inventory_each_time(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        scans = count_scans(monkeypatch)
        for index in range(8):
            engine.mint_or_reuse("PERSON", f"Person Number {index}")
            engine.mint_or_reuse("PERSON", f"Person Number {index}")  # a reuse, no write
        assert scans() <= 2, "one scan to establish trust, none after our own writes"


def test_an_edit_by_another_connection_is_caught_on_the_next_operation(profile: Path) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        engine.mint_or_reuse("PERSON", "Alice Example")
        engine.mint_or_reuse("PERSON", "Alice Example")  # trusted and cached
        tamper_vault(profile, "UPDATE entities SET lookup_digest = zeroblob(32) WHERE number = 1")
        with pytest.raises(VaultError):
            engine.mint_or_reuse("PERSON", "Bob Example")


def test_a_change_invisible_to_sqlite_is_seen_at_the_next_full_verification_not_before(
    profile: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A write that does not move ``data_version`` is the documented window."""
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        engine.mint_or_reuse("PERSON", "Alice Example")
        engine.mint_or_reuse("PERSON", "Alice Example")
        frozen = session._data_version()
        monkeypatch.setattr(session, "_data_version", lambda: frozen)
        # Make the cache agree with the frozen counter, as if the edit left it unmoved.
        assert session._verified is not None
        session._verified = storage._Verified(session._commit, session._verified.at, frozen)
        tamper_vault(profile, "UPDATE entities SET lookup_digest = zeroblob(32) WHERE number = 1")

        scans = count_scans(monkeypatch)
        VaultEngine(session).mint_or_reuse("PERSON", "Alice Example")
        assert scans() == 0, "inside the window nothing is rescanned"

        monkeypatch.setattr(storage, "_FULL_VERIFY_SECONDS", 0.0)
        with pytest.raises(VaultError):
            VaultEngine(session).mint_or_reuse("PERSON", "Alice Example")
