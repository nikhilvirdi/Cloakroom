"""Verify the encrypted vault with synthetic values and an injectable credential store."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import traceback
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from threading import Barrier, Event, Thread
from time import monotonic
from types import SimpleNamespace
from typing import NoReturn

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from cloakroom.configuration.models import Entity, Gazetteer, GazetteerAlias
from cloakroom.contracts import BlockedRestore, RestoreBlockReason, Restored
from cloakroom.errors import VaultError
from cloakroom.vault import _envelope, _keychain, _owner, storage
from cloakroom.vault.canonicalizer import Canonicalizer
from cloakroom.vault.engine import VaultEngine
from cloakroom.vault.storage import VaultStorage

_CANONICAL = b"fictional-alice-canonical"
_RESTORE = b'"Alice Fictional vault regression"'
_PRIVATE = "synthetic-private-vault-error"


class _TestKeychain:
    def __init__(self) -> None:
        self.entries: dict[str, str] = {}
        self.writes: list[str] = []
        self.before_set: Callable[[str, str], None] | None = None
        self.deny_reads = False
        self.before_delete: Callable[[str], None] | None = None

    def get_password(self, service: str, username: str) -> str | None:
        assert service == _keychain._SERVICE
        if self.deny_reads:
            raise PermissionError(_PRIVATE)
        return self.entries.get(username)

    def set_password(self, service: str, username: str, password: str) -> None:
        assert service == _keychain._SERVICE
        if self.before_set is not None:
            self.before_set(username, password)
        self.entries[username] = password
        self.writes.append(username)

    def delete_password(self, service: str, username: str) -> None:
        assert service == _keychain._SERVICE
        if self.before_delete is not None:
            self.before_delete(username)
        del self.entries[username]


@dataclass
class _Profile:
    directory: Path
    keychain: _TestKeychain

    @property
    def database(self) -> Path:
        return self.directory / "vault.db"

    @property
    def enrollment(self) -> storage._Enrollment:
        return storage._Enrollment.model_validate_json(self.keychain.entries[storage._ENROLLMENT])


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Profile:
    directory = tmp_path / "local-profile"
    keychain = _TestKeychain()
    monkeypatch.setattr(storage, "_profile_directory", lambda: directory)
    monkeypatch.setattr(_keychain, "_native_backend", lambda: keychain)
    return _Profile(directory, keychain)


@contextmanager
def _sqlite(path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path, timeout=0.5)) as database, database:
        yield database


def _read_local(vault: VaultStorage, entity: Entity, number: int) -> bytes | None:
    with vault._restore_snapshot({(entity, number)}) as (_, values):
        return None if values is None else values[entity, number][0]


def _seed(vault: VaultStorage, number: int = 1) -> None:
    vault.store_entity("PERSON", number, canonical=_CANONICAL, restore_value=_RESTORE)


def test_explicit_enrollment_keeps_independent_keys_in_native_store(profile: _Profile) -> None:
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("An empty profile must never open")
    assert profile.keychain.entries == {}
    assert not profile.database.exists()

    with VaultStorage.initialize() as vault:
        assert vault.lookup_by_canonical("PERSON", _CANONICAL) is None
        _seed(vault)
    with pytest.raises(VaultError):
        _read_local(vault, "PERSON", 1)

    record = profile.enrollment
    assert record.pending_commit is None
    assert record.nonce_floor == 1
    assert record.token_floors == {"PERSON": 1}
    account = record.master_id + ":master"
    master = bytes.fromhex(profile.keychain.entries[account])
    with _sqlite(profile.database) as database:
        wrapped = database.execute("SELECT wrapped_keys FROM vault_state").fetchone()[0]
    material = _envelope.unwrap(master, wrapped, storage._wrap_context(record))
    assert len(material) == 64
    assert material[:32] != material[32:] and master not in (material[:32], material[32:])
    assert set(profile.keychain.entries) == {account, storage._ENROLLMENT}
    assert profile.keychain.writes[:3] == [storage._ENROLLMENT, account, storage._ENROLLMENT]
    assert not list(profile.directory.glob("*.key"))

    with VaultStorage.open() as reopened:
        assert reopened.lookup_by_canonical("PERSON", _CANONICAL) == 1
        assert _read_local(reopened, "PERSON", 1) == _RESTORE


@pytest.mark.parametrize(
    "failure", ["missing", "malformed", "wrong-key", "noncanonical", "access-denied"]
)
def test_missing_invalid_or_unavailable_keys_never_trigger_replacement(
    profile: _Profile, failure: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with VaultStorage.initialize():
        pass
    account = profile.enrollment.master_id + ":master"
    if failure == "missing":
        del profile.keychain.entries[account]
    elif failure == "malformed":
        profile.keychain.entries[account] = _PRIVATE
    elif failure == "wrong-key":
        profile.keychain.entries[account] = bytes(32).hex()
    elif failure == "noncanonical":
        profile.keychain.entries[account] = "A" + "0" * 63
    else:
        profile.keychain.deny_reads = True

    writes = tuple(profile.keychain.writes)
    with pytest.raises(VaultError) as error, VaultStorage.open():
        pytest.fail("Invalid keychain state must fail closed")
    assert error.value.__context__ is None
    assert _PRIVATE not in "".join(traceback.format_exception(error.value))
    assert capsys.readouterr() == ("", "")
    assert tuple(profile.keychain.writes) == writes


@pytest.mark.parametrize("missing_db", [False, True])
def test_enrolled_profile_rejects_missing_authority_or_database(
    profile: _Profile, missing_db: bool
) -> None:
    with VaultStorage.initialize() as vault:
        _seed(vault)
    if missing_db:
        profile.database.unlink()
    else:
        del profile.keychain.entries[storage._ENROLLMENT]

    writes = tuple(profile.keychain.writes)
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("An incomplete profile must not open")
    with pytest.raises(VaultError), VaultStorage.initialize():
        pytest.fail("An incomplete profile must not enroll again")
    assert tuple(profile.keychain.writes) == writes


def test_registration_fence_survives_loss_of_database_and_enrollment(profile: _Profile) -> None:
    with VaultStorage.initialize() as vault:
        _seed(vault)
    profile.database.unlink()
    profile.keychain.entries.clear()
    with pytest.raises(VaultError), VaultStorage.initialize():
        pytest.fail("The existing local profile must stay fenced")
    assert profile.keychain.entries == {}


def test_native_backend_rejects_property_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KEYRING_PROPERTY_PREFERRED_COLLECTION", "unapproved")
    with pytest.raises(VaultError):
        _keychain._native_backend()


def test_typed_lookup_preserves_lossless_analytical_identity_and_distinct_versions(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as vault:
        _seed(vault)
        vault.store_entity("ORG", 1, canonical=_CANONICAL, restore_value=b'"fictional org"')
        vault.store_entity(
            "PERSON", 2, canonical=_CANONICAL, restore_value=_RESTORE, canonical_version=2
        )
        for number, representation in enumerate((b"12.50", b"12.5"), start=1):
            vault.store_entity(
                "AMOUNT", number, canonical=b"USD 12.5", restore_value=representation
            )
        assert vault.lookup_by_canonical("PERSON", _CANONICAL) == 1
        assert vault.lookup_by_canonical("PERSON", _CANONICAL, canonical_version=2) == 2
        assert vault.lookup_by_canonical("ORG", _CANONICAL) == 1
        assert vault.lookup_by_canonical("EMAIL", _CANONICAL) is None
        assert vault.lookup_by_canonical("AMOUNT", b"USD 12.5", restore_value=b"12.50") == 1
        assert vault.lookup_by_canonical("AMOUNT", b"USD 12.5", restore_value=b"12.5") == 2
        assert _read_local(vault, "AMOUNT", 1) == b"12.50"
        assert _read_local(vault, "AMOUNT", 2) == b"12.5"
        assert _read_local(vault, "EMAIL", 1) is None

    with _sqlite(profile.database) as database:
        digests = [item[0] for item in database.execute("SELECT lookup_digest FROM entities")]
    assert len(set(digests)) == 5


def test_digest_hit_must_match_decrypted_identity(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_lookup_digest", lambda *_args: bytes(32))
        with VaultStorage.initialize() as vault:
            _seed(vault)
            with pytest.raises(VaultError):
                vault.lookup_by_canonical("PERSON", b"unrelated person")
            with pytest.raises(VaultError):
                _read_local(vault, "PERSON", 1)
    # Reopen cleanly with intact keys and real _lookup_digest so decrypt_by_token exercises _decrypt.
    with VaultStorage.open() as reopened, pytest.raises(VaultError):
        _read_local(reopened, "PERSON", 1)


@pytest.mark.parametrize(
    ("column", "value", "entity_type", "number"),
    [
        ("ciphertext", bytes(40), "PERSON", 1),
        ("nonce", bytes(12), "PERSON", 1),
        ("lookup_digest", bytes(32), "PERSON", 1),
        ("entity_type", "ORG", "ORG", 1),
        ("number", 3, "PERSON", 3),
        ("canonical_version", 2, "PERSON", 1),
        ("revision", 2, "PERSON", 1),
    ],
)
def test_row_tampering_fails_authentication_and_reopen(
    profile: _Profile, column: str, value: object, entity_type: Entity, number: int
) -> None:
    with VaultStorage.initialize() as vault:
        _seed(vault)
        with _sqlite(profile.database) as database:
            database.execute(f"UPDATE entities SET {column} = ? WHERE number = 1", (value,))
        with pytest.raises(VaultError):
            _read_local(vault, entity_type, number)
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("The authenticated inventory must reject modified rows")


def test_database_rollback_refuses_to_open_an_older_authenticated_commit(profile: _Profile) -> None:
    with VaultStorage.initialize() as vault:
        _seed(vault, 9)
    older_bytes = profile.database.read_bytes()
    with VaultStorage.open() as vault:
        vault.store_entity("PERSON", 10, canonical=b"second", restore_value=b'"second"')
    profile.database.write_bytes(older_bytes)

    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("A previous valid SQLite commit cannot become current")


def test_nonce_leases_are_unique_across_reopen_and_entity_types(profile: _Profile) -> None:
    with VaultStorage.initialize() as vault:
        _seed(vault)
    with VaultStorage.open() as vault:
        vault.store_entity("ORG", 1, canonical=_CANONICAL, restore_value=_RESTORE)
    with _sqlite(profile.database) as database:
        nonces = [
            item[0] for item in database.execute("SELECT nonce FROM entities ORDER BY revision")
        ]
    assert nonces == [number.to_bytes(8, "big") + bytes(4) for number in (1, 2)]


def test_lease_exhaustion_precedes_encryption_and_preserves_the_floor(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(storage, "_MAX_LEASE", 1)
    with VaultStorage.initialize() as vault:
        _seed(vault)
        with pytest.raises(VaultError):
            vault.store_entity("ORG", 1, canonical=_CANONICAL, restore_value=_RESTORE)
    assert profile.enrollment.nonce_floor == 1
    with VaultStorage.open() as vault:
        assert _read_local(vault, "ORG", 1) is None


def test_failed_transaction_rolls_back_mapping_and_marker_but_burns_reservations(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as vault:
        _seed(vault, 9)
        previous = profile.enrollment.commit_id
        with _sqlite(profile.database) as database:
            database.execute(
                "CREATE TRIGGER fault BEFORE UPDATE ON vault_state BEGIN "
                f"SELECT RAISE(ABORT, '{_PRIVATE}'); END"
            )
        with pytest.raises(VaultError) as error:
            vault.store_entity("PERSON", 10, canonical=b"second", restore_value=b'"second"')
        assert _PRIVATE not in "".join(traceback.format_exception(error.value))
        assert error.value.__context__ is None
        with pytest.raises(VaultError):
            _read_local(vault, "PERSON", 9)

    with _sqlite(profile.database) as database:
        assert database.execute("SELECT number FROM entities").fetchall() == [(9,)]
        assert database.execute("SELECT commit_id FROM vault_state").fetchone() == (previous,)
    assert profile.enrollment.commit_id == previous
    assert profile.enrollment.pending_commit is not None
    assert profile.enrollment.nonce_floor == 2
    assert profile.enrollment.token_floors == {"PERSON": 10}
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("The incomplete mutation must stay fenced")


def test_encryption_failure_burns_the_nonce_before_any_database_write(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[bytes] = []

    class FailingCipher:
        def __init__(self, _key: bytes) -> None:
            pass

        def encrypt(self, nonce: bytes, _payload: bytes, _aad: bytes) -> bytes:
            record = profile.enrollment
            assert record.pending_commit is not None
            assert record.token_floors == {"PERSON": 1}
            assert nonce == record.nonce_floor.to_bytes(8, "big") + bytes(4)
            attempts.append(nonce)
            raise RuntimeError(_PRIVATE)

    monkeypatch.setattr(storage, "AESGCM", FailingCipher)
    with VaultStorage.initialize() as vault, pytest.raises(VaultError) as error:
        _seed(vault)
    assert len(attempts) == 1
    assert error.value.__context__ is None
    assert profile.enrollment.nonce_floor == 1
    with _sqlite(profile.database) as database:
        assert database.execute("SELECT count(*) FROM entities").fetchone() == (0,)
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("An uncertain encryption reservation cannot be reused")


def test_busy_session_refuses_an_operation_without_changing_state(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    with VaultStorage.initialize() as vault:
        _seed(vault)
        monkeypatch.setattr(storage, "_BUSY_TIMEOUT", 0.01)
        with vault._lock, pytest.raises(VaultError):
            _read_local(vault, "PERSON", 1)
        assert _read_local(vault, "PERSON", 1) == _RESTORE


def test_confirmation_failure_after_commit_withholds_the_mapping(profile: _Profile) -> None:
    with VaultStorage.initialize() as vault:
        previous = profile.enrollment.commit_id

        def fail_final_confirmation(account: str, data: str) -> None:
            if account == storage._ENROLLMENT and json.loads(data)["pending_commit"] is None:
                raise OSError(_PRIVATE)

        profile.keychain.before_set = fail_final_confirmation
        with pytest.raises(VaultError):
            _seed(vault)
        with pytest.raises(VaultError):
            _read_local(vault, "PERSON", 1)

    assert profile.enrollment.commit_id == previous
    assert (profile.directory / "keychain.pending").is_file()
    with _sqlite(profile.database) as database:
        assert database.execute("SELECT number FROM entities").fetchone() == (1,)
        assert database.execute("SELECT commit_id FROM vault_state").fetchone() == (
            profile.enrollment.pending_commit,
        )
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Unconfirmed storage must remain fenced")


def test_failed_enrollment_provisions_no_database_and_remains_fenced(profile: _Profile) -> None:
    def deny_key_entry(account: str, _data: str) -> None:
        if account.endswith(":master"):
            raise PermissionError(_PRIVATE)

    profile.keychain.before_set = deny_key_entry
    with pytest.raises(VaultError), VaultStorage.initialize():
        pytest.fail("Incomplete enrollment must fail")
    assert profile.enrollment.commit_id is None
    assert profile.enrollment.pending_commit is not None
    assert not profile.database.exists()
    with pytest.raises(VaultError), VaultStorage.initialize():
        pytest.fail("Interrupted enrollment must not generate replacement keys")


def test_timeout_keeps_native_operation_fenced_and_owner_held(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = Event()
    release = Event()
    session: VaultStorage
    with VaultStorage.initialize() as session:
        monkeypatch.setattr(storage, "_KEYCHAIN_TIMEOUT", 0.1)

        def wait_for_release(_name: str, _value: str) -> None:
            entered.set()
            release.wait(timeout=10)

        profile.keychain.before_set = wait_for_release
        try:
            with pytest.raises(VaultError):
                _seed(session)
            assert entered.is_set()
        except BaseException:
            release.set()
            raise

    try:
        with pytest.raises(OSError), _owner._take_owner(profile.directory):
            pytest.fail("A pending native call must retain process ownership")
    finally:
        worker = session._keychain._worker
        release.set()
        if worker is not None:
            worker.join(timeout=5)
    assert (profile.directory / "keychain.pending").is_file()


def test_keychain_worker_start_failure_releases_owner(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse_start(_thread: Thread) -> None:
        raise RuntimeError(_PRIVATE)

    with monkeypatch.context() as patch:
        patch.setattr(Thread, "start", refuse_start)
        with pytest.raises(VaultError), VaultStorage.initialize():
            pytest.fail("A failed worker must never initialize storage")
    with VaultStorage.initialize():
        assert profile.database.is_file()


def test_second_process_cannot_take_ownership(profile: _Profile) -> None:
    script = """
from pathlib import Path
import sys
from cloakroom.vault._owner import _take_owner
try:
    with _take_owner(Path(sys.argv[1])):
        pass
except OSError:
    raise SystemExit(17) from None
"""
    with VaultStorage.initialize():
        blocked = subprocess.run(
            [sys.executable, "-B", "-c", script, str(profile.directory)],
            capture_output=True,
            timeout=15,
            check=False,
        )
    assert blocked.returncode == 17
    assert blocked.stdout == blocked.stderr == b""


def test_existing_unenrolled_database_is_never_overwritten(
    profile: _Profile, tmp_path: Path
) -> None:
    # Copy an unrelated SQLite file into a native private directory.
    from cloakroom.vault._owner import _create_private_directory

    _create_private_directory(profile.directory)
    sample = tmp_path / "legacy.sqlite3"
    with _sqlite(sample) as database:
        database.execute("CREATE TABLE legacy (placeholder TEXT)")
    shutil.copyfile(sample, profile.database)
    before = profile.database.read_bytes()
    with pytest.raises(VaultError), VaultStorage.initialize():
        pytest.fail("A pre-existing database cannot trigger initialization")
    assert profile.database.read_bytes() == before
    assert profile.keychain.entries == {}


def test_sqlite_wal_and_backup_never_contain_originals_canonical_text_or_keys(
    profile: _Profile, tmp_path: Path
) -> None:
    backup = tmp_path / "copy.sqlite3"
    with VaultStorage.initialize() as vault, _sqlite(profile.database) as reader:
        assert reader.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM entities").fetchone()
        _seed(vault)
        recorded_wal = profile.database.with_name("vault.db-wal").read_bytes()
        other_connection = sqlite3.connect(profile.database)
        with closing(other_connection), _sqlite(backup) as destination:
            other_connection.backup(destination)
        files = (profile.database.read_bytes(), recorded_wal, backup.read_bytes())

    key_values = [
        value for name, value in profile.keychain.entries.items() if name != storage._ENROLLMENT
    ]
    for image in files:
        assert _CANONICAL not in image
        assert _RESTORE not in image
        assert all(
            value.encode() not in image and bytes.fromhex(value) not in image
            for value in key_values
        )
    if os.name != "nt":
        assert profile.directory.stat().st_mode & 0o077 == 0
        assert profile.database.stat().st_mode & 0o077 == 0


def _restore(engine: VaultEngine, arguments: object) -> Restored:
    result = engine.restore(arguments)
    assert isinstance(result, Restored)
    assert result.vault_generation_id is not None
    return result


def test_typed_normalization_aliases_and_explicit_identity_scope(profile: _Profile) -> None:
    aliases = (
        GazetteerAlias(entity="PERSON", canonical="Alice Fictional", variants=["A. Fictional"]),
    )
    with VaultStorage.initialize() as storage_session:
        engine = VaultEngine(storage_session, aliases=aliases)
        person = engine.mint_or_reuse("PERSON", "Dr. \uff21lice   Fictional")
        assert engine.mint_or_reuse("PERSON", "A. FICTIONAL") == person
        assert _restore(engine, {"person": person}).restored_arguments == (
            '{"person":"Dr. \uff21lice   Fictional"}'.encode()
        )
        assert (
            engine.mint_or_reuse("PERSON", "Alice Fictional", identity_scope="account-2") != person
        )
        assert engine.mint_or_reuse("ORG", "Alice Fictional") == "[ORG_1]"
        assert engine.mint_or_reuse("PHONE", "+1 (202) 555-0101") == engine.mint_or_reuse(
            "PHONE", "+\u0661\u0662\u0660\u0662\u0665\u0665\u0665\u0660\u0661\u0660\u0661"
        )
        assert engine.mint_or_reuse("ACCT", "0001-200 99") == engine.mint_or_reuse(
            "ACCT", "000120099"
        )
        assert engine.mint_or_reuse("EMAIL", "A@EXAMPLE.test") == engine.mint_or_reuse(
            "EMAIL", "A@example.TEST"
        )
        assert engine.mint_or_reuse("EMAIL", "a@example.test") != "[EMAIL_1]"
        assert engine.mint_or_reuse("SECRET", "SyntheticCase") != engine.mint_or_reuse(
            "SECRET", "syntheticcase"
        )
        changed_aliases = (
            GazetteerAlias(
                entity="PERSON", canonical="Another Fictional", variants=["A. Fictional"]
            ),
        )
        updated = VaultEngine(storage_session, aliases=changed_aliases)
        assert updated.mint_or_reuse("PERSON", "A. Fictional") != person
        assert _restore(updated, {"person": person}).restored_arguments == (
            '{"person":"Dr. \uff21lice   Fictional"}'.encode()
        )


def test_aliases_reject_ambiguous_canonicalization_and_keep_secrets_exact(
    profile: _Profile,
) -> None:
    conflicting = (
        GazetteerAlias(entity="PERSON", canonical="Alice Fictional", variants=["Dr. F. Example"]),
        GazetteerAlias(entity="PERSON", canonical="Bob Fictional", variants=["F. Example"]),
    )
    with VaultStorage.initialize() as session:
        with pytest.raises(VaultError):
            VaultEngine(session, aliases=conflicting)
        configured = Gazetteer(
            aliases=[
                GazetteerAlias(entity="SECRET", canonical="One", variants=["one"]),
                GazetteerAlias(entity="QUANTITY", canonical="mW", variants=["milliwatt"]),
                GazetteerAlias(entity="QUANTITY", canonical="MW", variants=["megawatt"]),
            ]
        )
        engine = VaultEngine(session, aliases=configured.aliases)
        assert engine.mint_or_reuse("SECRET", "One") == "[SECRET_1]"
        assert engine.mint_or_reuse("SECRET", "one") == "[SECRET_2]"
        assert _restore(engine, {"secret": "[SECRET_2]"}).restored_arguments == b'{"secret":"one"}'
        assert engine.mint_or_reuse("PERSON", "Alice Fictional") == "[PERSON_1]"


def test_analytical_identity_and_restoration_preserve_scale_kind_date_and_units(
    profile: _Profile,
) -> None:
    aliases = (
        GazetteerAlias(entity="AMOUNT", canonical="INR", variants=["Rs."]),
        GazetteerAlias(entity="QUANTITY", canonical="kg", variants=["kilograms"]),
    )
    canonicalizer = Canonicalizer(aliases)
    direct, number = canonicalizer.prepare("AMOUNT", b"12.50", measure="INR")
    lexical, string = canonicalizer.prepare("AMOUNT", "Rs. 12.5")
    assert direct == lexical
    assert (number, string) == (b"12.50", b'"Rs. 12.5"')
    assert canonicalizer.prepare("DATE", "0001-01-01")[1] == b'"0001-01-01"'
    assert (
        canonicalizer.prepare("QUANTITY", "12 kilograms")[0]
        == canonicalizer.prepare("QUANTITY", b"12.0", measure="kg")[0]
    )
    assert (
        canonicalizer.prepare("QUANTITY", b"12.0", measure="mW")[0]
        != canonicalizer.prepare("QUANTITY", b"12.0", measure="MW")[0]
    )

    with VaultStorage.initialize() as session:
        engine = VaultEngine(session, aliases=aliases)
        amount = engine.mint_or_reuse("AMOUNT", b"-9007199254740993.000001E+02", measure="USD")
        rounded_form = engine.mint_or_reuse("AMOUNT", "12.50", measure="INR")
        assert engine.mint_or_reuse("AMOUNT", "12.50", measure="Rs.") == rounded_form
        assert engine.mint_or_reuse("AMOUNT", b"12.50", measure="INR") != rounded_form
        assert engine.mint_or_reuse("AMOUNT", "12.50", measure="USD") != rounded_form
        assert engine.mint_or_reuse("AMOUNT", "12.5", measure="INR") != rounded_form
        date = engine.mint_or_reuse("DATE", "29/11/2026", date_format="%d/%m/%Y")
        quantity = engine.mint_or_reuse("QUANTITY", b"-0.00", measure="")
        result = _restore(
            engine,
            {
                "amount": amount,
                "description": f"Amount {amount}; date {date}",
                "quantity": quantity,
                "date": date,
            },
        )
        assert result.restored_arguments == (
            b'{"amount":-9007199254740993.000001E+02,"date":"29/11/2026",'
            b'"description":"Amount -9007199254740993.000001E+02; date 29/11/2026","quantity":-0.00}'
        )
        with pytest.raises(VaultError):
            engine.mint_or_reuse("DATE", "2026-11-29T00:00:00Z", date_format="%Y-%m-%dT00:00:00Z")
        for invalid_date in ("2026-02-29", "10/11/2026", "2026-11-29T00:00:00Z"):
            with pytest.raises(VaultError):
                engine.mint_or_reuse("DATE", invalid_date)
        with pytest.raises(VaultError):
            engine.mint_or_reuse("AMOUNT", "USD 12.5", measure="EUR")
        with pytest.raises(VaultError):
            engine.mint_or_reuse("AMOUNT", "12.5")


@pytest.mark.parametrize(
    "invalid",
    [
        "[PERSON_008]",
        "[PERSON_0]",
        "[PERSON_-1]",
        "[PERSON-1]",
        "[PERSON_1",
        "[person_1]",
        "[PERSON_\u0661]",
        "[\uff30\uff25\uff32\uff33\uff2f\uff2e_\uff11]",
        "[PERSON]",
        "[UNKNOWN_1]",
        "[MED-ID_1]",
        "[MED-ID-1]",
        "[MED-ID]",
        "[_PERSON_1]",
        "[_UNKNOWN_1]",
        "[PERSON_999999999999999999999]",
        "[PERSON_9]",
        "[EMAIL_1]",
    ],
)
def test_mixed_restore_blocks_unknown_invalid_and_wrong_type_tokens(
    profile: _Profile, invalid: str
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        known = engine.mint_or_reuse("PERSON", _PRIVATE)
        bad = engine.restore({"known": [known], "nested": {"input": "text " + invalid}})
        assert bad == BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)
        assert not hasattr(bad, "restored_arguments")
        assert _PRIVATE not in repr(bad)
        prose = _restore(
            engine,
            {
                "known": known,
                "notes": "[EXPLANATORY_NOTE] [UTF-8] [RFC-1918] [Date-Range] [1_000]",
            },
        )
        assert prose.used_placeholders
        assert prose.restored_arguments == json.dumps(
            {
                "known": _PRIVATE,
                "notes": "[EXPLANATORY_NOTE] [UTF-8] [RFC-1918] [Date-Range] [1_000]",
            },
            separators=(",", ":"),
        ).encode("utf-8")
        assert engine.restore({known: "field name"}) == bad


def test_restore_uses_one_snapshot_preserves_literal_nested_tokens_and_checks_schema(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        address = engine.mint_or_reuse("EMAIL", "private@example.test")
        secret = engine.mint_or_reuse("SECRET", "literal [EMAIL_1]")
        args = f'{{"x":[ "{address}", "repeat {address}", "{secret}", 1.00E+100 ]}}'.encode()
        result = _restore(engine, args)
        assert result.contains_identifier_tier
        assert [entity.placeholder for entity in result.used_placeholders] == [address, secret]
        assert result.restored_arguments == (
            b'{"x":["private@example.test","repeat private@example.test","literal [EMAIL_1]",1.00E+100]}'
        )
        checked = engine.restore(
            args, validate_arguments=lambda raw: raw == result.restored_arguments
        )
        assert isinstance(checked, Restored)
        assert checked.restored_arguments == result.restored_arguments
        assert engine.restore(args, validate_arguments=lambda _: False) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        assert engine.restore(b'{"x":1,"x":2}') == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )


def test_mint_reuses_exact_identity_under_concurrency_and_allocates_past_99(
    profile: _Profile,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(storage, "_BUSY_TIMEOUT", 4.0)
    with VaultStorage.initialize() as session:
        _seed(session, 99)
        engine = VaultEngine(session)
        gate = Barrier(6)

        def mint(index: int) -> str:
            gate.wait(timeout=8)
            name = "Same Fictional" if index % 2 == 0 else f"Distinct Fictional {index}"
            return engine.mint_or_reuse("PERSON", name)

        with ThreadPoolExecutor(max_workers=6) as workers:
            tokens = list(workers.map(mint, range(6)))
        assert len(set(tokens[::2])) == 1
        assert set(tokens) == {f"[PERSON_{number}]" for number in range(100, 104)}
        assert profile.enrollment.token_floors == {"PERSON": 103}
        assert profile.enrollment.nonce_floor == 5
    with VaultStorage.open() as session:
        assert VaultEngine(session).mint_or_reuse("PERSON", "same fictional") == tokens[0]


def test_rotate_rekeys_retained_values_and_wipe_keeps_only_high_water_marks(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        person = engine.mint_or_reuse("PERSON", "An Example")
        card = engine.mint_or_reuse("ACCT", "0012-002")
        generation = _restore(engine, {"person": person}).vault_generation_id
        before = profile.enrollment
        engine.rotate()
        after_rotate = profile.enrollment
        assert after_rotate.key_id != before.key_id
        assert after_rotate.retired_generation_id == generation
        assert generation is not None and not engine.is_current_generation(generation)
        assert engine.restore({"person": person}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        assert engine.restore({"card": card}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        assert engine.mint_or_reuse("PERSON", "an example") == "[PERSON_2]"
        assert (
            _restore(engine, {"account": "[ACCT_2]"}).restored_arguments
            == b'{"account":"0012-002"}'
        )
        assert not any(name.startswith(before.key_id) for name in profile.keychain.entries)

        engine.wipe()
        assert profile.enrollment.token_floors == {"PERSON": 2, "ACCT": 2}
        assert profile.enrollment.retired_generation_id == after_rotate.generation_id
        assert not any(name.startswith(after_rotate.key_id) for name in profile.keychain.entries)
        assert engine.restore({"card": "[ACCT_2]"}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        assert engine.mint_or_reuse("PERSON", "New Example") == "[PERSON_3]"
    with VaultStorage.open() as session:
        assert (
            _restore(VaultEngine(session), {"person": "[PERSON_3]"}).restored_arguments
            == b'{"person":"New Example"}'
        )


def test_generation_cutoff_discards_restore_when_maintenance_runs_during_schema_check(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        token = engine.mint_or_reuse("PERSON", "Sensitive Example")

        def validate(raw: bytes) -> bool:
            assert raw == b'{"person":"Sensitive Example"}'
            engine.rotate()
            return True

        assert engine.restore({"person": token}, validate_arguments=validate) == BlockedRestore(
            RestoreBlockReason.VAULT_UNAVAILABLE
        )


@pytest.mark.parametrize("kind", ["rotate", "wipe"])
@pytest.mark.parametrize(
    "phase", ["keys", "reservation", "transaction", "partial-retirement", "activation"]
)
def test_maintenance_recovers_once_from_verified_source_or_target(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch, kind: str, phase: str
) -> None:
    def interrupt(*_args: object, **_kwargs: object) -> NoReturn:
        raise VaultError()

    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        assert engine.mint_or_reuse("PERSON", "An Example") == "[PERSON_1]"
        original = profile.enrollment
        with monkeypatch.context() as patch:
            if phase == "keys":
                patch.setattr(storage, "_prepare_keys", interrupt)
            elif phase == "reservation":
                patch.setattr(storage, "_replace_generation", interrupt)
            elif phase == "transaction":
                patch.setattr(storage, "_write_commit", interrupt)
            elif phase == "partial-retirement":
                delete = _keychain._Keychain.delete

                def partial(
                    keychain: _keychain._Keychain, account: str, *, deadline: float
                ) -> None:
                    delete(keychain, account, deadline=deadline)
                    if account == original.master_id + ":master":
                        interrupt()

                patch.setattr(_keychain._Keychain, "delete", partial)
            else:
                set_enrollment = storage._set_enrollment

                def activation(
                    keychain: _keychain._Keychain, enrollment: storage._Enrollment, deadline: float
                ) -> None:
                    if enrollment.pending_commit is None:
                        interrupt()
                    set_enrollment(keychain, enrollment, deadline)

                patch.setattr(storage, "_set_enrollment", activation)
            with pytest.raises(VaultError):
                if kind == "rotate":
                    engine.rotate()
                else:
                    engine.wipe()
        assert engine.restore({"name": "[PERSON_1]"}) == BlockedRestore(
            RestoreBlockReason.VAULT_UNAVAILABLE
        )
    interrupted = profile.enrollment
    assert interrupted.pending_commit is not None
    assert interrupted.maintenance is not None

    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("An interrupted generation cannot serve before recovery")
    with VaultStorage.recover() as session:
        engine = VaultEngine(session)
        if kind == "rotate":
            expected = 3 if phase in {"reservation", "transaction"} else 2
            assert engine.mint_or_reuse("PERSON", "an example") == f"[PERSON_{expected}]"
            assert profile.enrollment.nonce_floor == expected - 1
        else:
            assert engine.mint_or_reuse("PERSON", "Different Example") == "[PERSON_2]"
        assert engine.restore({"name": "[PERSON_1]"}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
    confirmed = profile.enrollment
    assert confirmed.pending_commit is None and confirmed.maintenance is None
    assert confirmed.retired_generation_id == original.generation_id
    assert not any(name.startswith(original.key_id) for name in profile.keychain.entries)
    with VaultStorage.recover():
        assert profile.enrollment == confirmed


def test_ambiguous_key_deletion_fences_maintenance_and_survives_restart(profile: _Profile) -> None:
    with VaultStorage.initialize() as session:
        _seed(session)
        prior = profile.enrollment

        def denied(_username: str) -> None:
            raise OSError(_PRIVATE)

        profile.keychain.before_delete = denied
        with pytest.raises(VaultError) as failure:
            session.wipe()
        assert _PRIVATE not in repr(failure.value)
    assert profile.enrollment.pending_commit is not None
    assert (profile.directory / "keychain.pending").is_file()
    assert prior.key_id + ":master" in profile.keychain.entries
    profile.keychain.before_delete = None
    with pytest.raises(VaultError), VaultStorage.recover():
        pytest.fail("An ambiguous mutation needs independent quiescence evidence")


@pytest.mark.parametrize("committed", [False, True])
def test_interrupted_mint_recovery_confirms_or_burns_without_reusing_nonce(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch, committed: bool
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        with monkeypatch.context() as patch:
            enrollment_writer = storage._set_enrollment

            def stop_confirm(
                keychain: _keychain._Keychain, enrollment: storage._Enrollment, deadline: float
            ) -> None:
                if enrollment.pending_commit is None:
                    raise VaultError()
                enrollment_writer(keychain, enrollment, deadline)

            def stop_transaction(*_args: object) -> NoReturn:
                raise VaultError()

            if committed:
                patch.setattr(storage, "_set_enrollment", stop_confirm)
            else:
                patch.setattr(storage, "_write_commit", stop_transaction)
            with pytest.raises(VaultError):
                engine.mint_or_reuse("PERSON", "Fictional")
    assert profile.enrollment.nonce_floor == 1
    assert profile.enrollment.token_floors == {"PERSON": 1}
    with VaultStorage.recover() as session:
        engine = VaultEngine(session)
        assert engine.mint_or_reuse("PERSON", "Fictional") == (
            "[PERSON_1]" if committed else "[PERSON_2]"
        )
    assert profile.enrollment.nonce_floor == (1 if committed else 2)


def test_initial_enrollment_resumes_existing_intent_and_never_replaces_keys(
    profile: _Profile,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stop_database(*_args: object) -> NoReturn:
        raise VaultError()

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_write_initial_state", stop_database)
        with pytest.raises(VaultError), VaultStorage.initialize():
            pytest.fail("Initialization must remain pending")
    key_id = profile.enrollment.key_id
    keys = {
        name: value for name, value in profile.keychain.entries.items() if name.startswith(key_id)
    }
    assert set(keys) == {key_id + ":master"}
    with VaultStorage.recover() as session:
        assert VaultEngine(session).mint_or_reuse("PERSON", "Fictional") == "[PERSON_1]"
    assert all(profile.keychain.entries[name] == value for name, value in keys.items())


def test_current_backup_reopens_and_declared_coordinated_rollback_is_fenced(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        assert engine.mint_or_reuse("PERSON", "Fictional") == "[PERSON_1]"
    baseline_image = profile.database.read_bytes()
    baseline_entries = dict(profile.keychain.entries)

    profile.database.write_bytes(baseline_image)
    with VaultStorage.open() as session:
        assert _restore(VaultEngine(session), {"name": "[PERSON_1]"}).restored_arguments == (
            b'{"name":"Fictional"}'
        )
        session.wipe()
    profile.database.write_bytes(baseline_image)
    with pytest.raises(VaultError), VaultStorage.recover():
        pytest.fail("An older SQLite-only backup must stay fenced")

    # Undisclosed coordinated rollback is indistinguishable when both trusted stores agree.
    profile.keychain.entries = baseline_entries
    with VaultStorage.open() as session:
        assert _read_local(session, "PERSON", 1) == b'"Fictional"'

    VaultStorage.fence_rollback()
    for start in (VaultStorage.open, VaultStorage.recover, VaultStorage.initialize):
        with pytest.raises(VaultError), start():
            pytest.fail("A declared rollback must stay fenced even if both stores agree")


def test_suppressed_sqlite_marker_update_never_releases_a_placeholder(profile: _Profile) -> None:
    with VaultStorage.initialize() as session:
        with _sqlite(profile.database) as database:
            database.execute(
                "CREATE TRIGGER ignore_marker BEFORE UPDATE ON vault_state "
                "BEGIN SELECT RAISE(IGNORE); END"
            )
        with pytest.raises(VaultError):
            VaultEngine(session).mint_or_reuse("PERSON", "Fictional")
    with _sqlite(profile.database) as database:
        assert database.execute("SELECT count(*) FROM entities").fetchone() == (0,)
        database.execute("DROP TRIGGER ignore_marker")
    with VaultStorage.recover() as session:
        assert VaultEngine(session).mint_or_reuse("PERSON", "Fictional") == "[PERSON_2]"


def test_mid_rotation_encryption_failures_burn_nonces_across_double_crash(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed_nonces: list[tuple[bytes, bytes]] = []
    calls = 0
    fail_on = frozenset({2, 4})

    class TrackedCipher:
        def __init__(self, key: bytes) -> None:
            self._key = key
            self._inner = AESGCM(key)

        def encrypt(self, nonce: bytes, data: bytes, aad: bytes) -> bytes:
            nonlocal calls
            calls += 1
            observed_nonces.append((self._key, nonce))
            if calls in fail_on:
                raise RuntimeError(_PRIVATE)
            return self._inner.encrypt(nonce, data, aad)

        def decrypt(self, nonce: bytes, data: bytes, aad: bytes) -> bytes:
            return self._inner.decrypt(nonce, data, aad)

    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        assert engine.mint_or_reuse("PERSON", "Alice Example") == "[PERSON_1]"
        assert engine.mint_or_reuse("ORG", "Lakeview Example") == "[ORG_1]"
        assert engine.mint_or_reuse("EMAIL", "billing@lakeview.example") == "[EMAIL_1]"

    observed_nonces.clear()
    calls = 0
    with monkeypatch.context() as patch:
        patch.setattr(storage, "AESGCM", TrackedCipher)
        with VaultStorage.open() as session, pytest.raises(VaultError):
            session.rotate()
        with pytest.raises(VaultError), VaultStorage.recover():
            pytest.fail("Second crash during rotation retry must remain pending")
        with VaultStorage.recover() as recovered:
            re_engine = VaultEngine(recovered)
            restored = _restore(
                re_engine,
                {"p": "[PERSON_4]", "o": "[ORG_4]", "e": "[EMAIL_4]"},
            )
            assert (
                restored.restored_arguments
                == b'{"e":"billing@lakeview.example","o":"Lakeview Example","p":"Alice Example"}'
            )
            for retired in ("[PERSON_1]", "[ORG_1]", "[EMAIL_1]"):
                assert re_engine.restore({"stale": retired}) == BlockedRestore(
                    RestoreBlockReason.INVALID_PLACEHOLDER
                )

    assert len(observed_nonces) == 7
    assert len(set(observed_nonces)) == 7
    with _sqlite(profile.database) as database:
        db_nonces = [
            row[0] for row in database.execute("SELECT nonce FROM entities ORDER BY revision")
        ]
    assert db_nonces == [ordinal.to_bytes(8, "big") + bytes(4) for ordinal in (7, 8, 9)]
    assert profile.enrollment.nonce_floor == 9
    assert profile.enrollment.token_floors == {"PERSON": 4, "ORG": 4, "EMAIL": 4}
    with VaultStorage.recover() as idempotent:
        assert VaultEngine(idempotent).is_current_generation(profile.enrollment.generation_id)


def test_tampered_inventory_cannot_turn_a_live_hit_into_a_committed_miss(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as session:
        _seed(session)
        before = profile.enrollment
        with _sqlite(profile.database) as database:
            database.execute("UPDATE entities SET lookup_digest = ? WHERE number = 1", (bytes(32),))
        with pytest.raises(VaultError):
            session.mint_or_reuse("PERSON", canonical=_CANONICAL, restore_value=_RESTORE)
        assert profile.enrollment == before
        with _sqlite(profile.database) as database:
            assert database.execute("SELECT COUNT(*) FROM entities").fetchone() == (1,)


def test_rotation_preflight_preserves_authenticated_source_at_token_capacity(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(storage, "_MAX_NUMBER", 3)
    with VaultStorage.initialize() as session:
        _seed(session, 3)
        before = profile.enrollment
        keys = dict(profile.keychain.entries)
        with pytest.raises(VaultError):
            session.rotate()
        assert profile.enrollment == before
        assert profile.keychain.entries == keys
        assert _read_local(session, "PERSON", 3) == _RESTORE


def test_rotation_capacity_recovery_retains_source_and_burns_reserved_numbers(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(storage, "_MAX_NUMBER", 3)

    def interrupted_rewrite(*_args: object) -> None:
        raise VaultError()

    with VaultStorage.initialize() as session:
        _seed(session, 2)
        source = profile.enrollment
        with monkeypatch.context() as patch:
            patch.setattr(storage, "_replace_generation", interrupted_rewrite)
            with pytest.raises(VaultError):
                session.rotate()
        pending = profile.enrollment
        assert pending.maintenance is not None
        target_key = pending.maintenance.key_id
        assert pending.token_floors["PERSON"] == 3

    with VaultStorage.recover() as recovered:
        active = profile.enrollment
        assert active.maintenance is None
        assert active.pending_commit is None
        assert active.generation_id == source.generation_id
        assert active.token_floors["PERSON"] == 3
        assert _read_local(recovered, "PERSON", 2) == _RESTORE
        assert _read_local(recovered, "PERSON", 3) is None
        assert not any(key.startswith(target_key) for key in profile.keychain.entries)
        with pytest.raises(VaultError):
            recovered.store_entity("PERSON", 3, canonical=b"unused", restore_value=b'"unused"')


def test_rotation_lease_exhaustion_fails_before_rewriting_generation(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        assert engine.mint_or_reuse("PERSON", "Alice Example") == "[PERSON_1]"
        assert engine.mint_or_reuse("ORG", "Lakeview Example") == "[ORG_1]"
        real_commit = storage._write_commit

        def fail_first_commit(*args: object) -> None:
            raise VaultError()

        # Fail once during rotation after reserving maintenance.nonce_floor=2, then exceed cap on retry.
        with monkeypatch.context() as patch:
            patch.setattr(storage, "_write_commit", fail_first_commit)
            with pytest.raises(VaultError):
                engine.rotate()
        assert callable(real_commit)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_MAX_LEASE", 2)
        with pytest.raises(VaultError), VaultStorage.recover():
            pytest.fail("Rotation retry exceeding _MAX_LEASE must fail closed")

    with VaultStorage.recover() as recovered:
        re_engine = VaultEngine(recovered)
        assert (
            _restore(re_engine, {"p": "[PERSON_3]", "o": "[ORG_3]"}).restored_arguments
            == b'{"o":"Lakeview Example","p":"Alice Example"}'
        )


def test_rotation_recovers_from_partial_key_creation_and_reservation_write_failure(
    profile: _Profile,
) -> None:
    for mode in ("partial-new-keys", "reserved-enrollment-write"):
        local_dir = profile.directory.parent / f"local-{mode}"
        local_keychain = _TestKeychain()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(storage, "_profile_directory", lambda d=local_dir: d)
            patch.setattr(_keychain, "_native_backend", lambda k=local_keychain: k)
            with VaultStorage.initialize() as session:
                assert VaultEngine(session).mint_or_reuse("PERSON", "Alice Example") == "[PERSON_1]"
                target_new_key: dict[str, str] = {}

                def fault(
                    account: str,
                    value: str,
                    *,
                    m: str = mode,
                    cap: dict[str, str] = target_new_key,
                ) -> None:
                    if account == storage._ENROLLMENT:
                        parsed = json.loads(value)
                        if m == "partial-new-keys" and parsed.get("maintenance") is not None:
                            cap["key_id"] = parsed["maintenance"]["key_id"]
                        elif (
                            m == "reserved-enrollment-write"
                            and parsed.get("maintenance") is not None
                            and parsed["maintenance"]["nonce_floor"] > 0
                        ):
                            raise OSError(_PRIVATE)
                    elif (
                        m == "partial-new-keys"
                        and account.endswith(":master")
                        and account.startswith(cap.get("key_id", "none"))
                    ):
                        raise OSError(_PRIVATE)

                local_keychain.before_set = fault
                with pytest.raises(VaultError):
                    session.rotate()
                local_keychain.before_set = None

            pending_marker = local_dir / "keychain.pending"
            assert pending_marker.is_file()
            with pytest.raises(VaultError), VaultStorage.recover():
                pytest.fail("Ambiguous pending keychain mutation must stay fenced")
            pending_marker.unlink()

            with VaultStorage.recover() as recovered:
                assert (
                    VaultEngine(recovered).mint_or_reuse("PERSON", "alice example") == "[PERSON_2]"
                )
            with VaultStorage.recover() as again:
                assert VaultEngine(again).mint_or_reuse("PERSON", "alice example") == "[PERSON_2]"


def test_empty_vault_rotation_and_wipe_transition_generations_and_retire_keys(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as session:
        gen0 = profile.enrollment
        session.rotate()
        gen1 = profile.enrollment
        assert gen1.generation_id != gen0.generation_id
        assert gen1.key_id != gen0.key_id
        assert gen1.retired_generation_id == gen0.generation_id
        assert not any(name.startswith(gen0.key_id) for name in profile.keychain.entries)
        assert VaultEngine(session).mint_or_reuse("PERSON", "Alice Example") == "[PERSON_1]"

        session.wipe()
        gen2 = profile.enrollment
        assert gen2.retired_generation_id == gen1.generation_id
        assert not any(name.startswith(gen1.key_id) for name in profile.keychain.entries)
        assert VaultEngine(session).mint_or_reuse("PERSON", "Alice Example") == "[PERSON_2]"


def test_cross_vault_and_cross_generation_row_transplant_fails_authentication(
    profile: _Profile, tmp_path: Path
) -> None:
    with VaultStorage.initialize() as session:
        assert VaultEngine(session).mint_or_reuse("PERSON", "Alice Vault A") == "[PERSON_1]"
        with _sqlite(profile.database) as db:
            gen1_row = db.execute(f"SELECT {storage._COLUMNS} FROM entities").fetchone()
        session.rotate()
        assert VaultEngine(session).mint_or_reuse("ORG", "Org Gen 2") == "[ORG_1]"
        with _sqlite(profile.database) as db:
            gen2_row = db.execute(
                f"SELECT {storage._COLUMNS} FROM entities WHERE entity_type = 'ORG'"
            ).fetchone()

    other_dir = tmp_path / "vault-b"
    other_keychain = _TestKeychain()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: other_dir)
        patch.setattr(_keychain, "_native_backend", lambda: other_keychain)
        with VaultStorage.initialize() as session_b:
            assert VaultEngine(session_b).mint_or_reuse("PERSON", "Bob Vault B") == "[PERSON_1]"
            with _sqlite(other_dir / "vault.db") as db_b:
                vault_b_row = db_b.execute(f"SELECT {storage._COLUMNS} FROM entities").fetchone()

    assert gen1_row is not None and gen2_row is not None and vault_b_row is not None
    # Transplant Vault B's valid row into Vault A's slot 1 (same table shape, foreign vault/gen/key).
    for foreign in (vault_b_row, gen1_row):
        backup = profile.database.read_bytes()
        with _sqlite(profile.database) as db:
            db.execute(
                "UPDATE entities SET canonical_version=?, record_version=?, lookup_digest=?, nonce=?, ciphertext=? "
                "WHERE entity_type='PERSON' AND number=2",
                (foreign[2], foreign[3], foreign[4], foreign[5], foreign[6]),
            )
        with pytest.raises(VaultError), VaultStorage.open():
            pytest.fail("Transplanted row from foreign vault or retired generation must fail")
        profile.database.write_bytes(backup)


def test_multi_row_swap_tag_flip_floor_tampering_and_mid_session_deletion_fail(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        assert engine.mint_or_reuse("PERSON", "Alice Example") == "[PERSON_1]"
        assert engine.mint_or_reuse("PERSON", "Bob Example") == "[PERSON_2]"
    baseline = profile.database.read_bytes()
    baseline_enrollment = profile.keychain.entries[storage._ENROLLMENT]

    # 1. Cross-row encrypted payload swap within the same vault fails AAD & root check.
    with _sqlite(profile.database) as db:
        r1 = db.execute(
            "SELECT lookup_digest, nonce, ciphertext FROM entities WHERE number = 1"
        ).fetchone()
        r2 = db.execute(
            "SELECT lookup_digest, nonce, ciphertext FROM entities WHERE number = 2"
        ).fetchone()
        assert r1 is not None and r2 is not None
        db.execute(
            "UPDATE entities SET lookup_digest=?, nonce=?, ciphertext=? WHERE number = 1",
            (b"\xff" * 32, b"\xff" * 12, r1[2]),
        )
        db.execute(
            "UPDATE entities SET lookup_digest=?, nonce=?, ciphertext=? WHERE number = 2", r1
        )
        db.execute(
            "UPDATE entities SET lookup_digest=?, nonce=?, ciphertext=? WHERE number = 1", r2
        )
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Swapped multi-row ciphertexts must fail authentication")
    profile.database.write_bytes(baseline)

    # 2. Single-bit flip inside AES-GCM authentication tag preserves length and still fails.
    with _sqlite(profile.database) as db:
        raw_ct = bytes(db.execute("SELECT ciphertext FROM entities WHERE number = 1").fetchone()[0])
        flipped = raw_ct[:-1] + bytes([raw_ct[-1] ^ 0x01])
        db.execute("UPDATE entities SET ciphertext = ? WHERE number = 1", (flipped,))
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Single-bit tag corruption must fail opening")
    profile.database.write_bytes(baseline)

    # 3. Enrollment token_floor / nonce_floor lowered below committed SQLite rows fails inventory check.
    for field, mutated in (("token_floors", {"PERSON": 1}), ("nonce_floor", 1)):
        bad_record = profile.enrollment.model_copy(update={field: mutated})
        profile.keychain.entries[storage._ENROLLMENT] = bad_record.model_dump_json()
        with pytest.raises(VaultError), VaultStorage.open():
            pytest.fail("Inventory must fail when SQLite rows exceed enrollment floors")
        profile.keychain.entries[storage._ENROLLMENT] = baseline_enrollment

    # 4. Vault state seal tampering and mid-session external deletion fail closed.
    with _sqlite(profile.database) as db:
        db.execute("UPDATE vault_state SET seal = ? WHERE singleton = 1", (bytes(32),))
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Forged vault_state seal must fail open")
    profile.database.write_bytes(baseline)

    with VaultStorage.open() as live:
        with _sqlite(profile.database) as db:
            db.execute("DELETE FROM entities WHERE number = 2")
        with pytest.raises(VaultError):
            _read_local(live, "PERSON", 1)
    profile.database.write_bytes(baseline)


def test_fresh_session_decrypt_and_analytical_collision_reject_mismatch(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_lookup_digest", lambda *_args: bytes(32))
        with VaultStorage.initialize() as session:
            session.store_entity(
                "AMOUNT", 1, canonical=b"USD\0\0\0\x050:125:-1", restore_value=b"12.50"
            )
        with VaultStorage.open() as s1, pytest.raises(VaultError):
            s1.lookup_by_canonical("AMOUNT", b"USD\0\0\0\x050:125:-1", restore_value=b"12.5")
    with VaultStorage.open() as s2, pytest.raises(VaultError):
        _read_local(s2, "AMOUNT", 1)


def test_pre_rotation_and_wal_sidecar_rollback_and_mismatched_recovery_fail(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as session, _sqlite(profile.database) as reader:
        assert reader.execute("PRAGMA journal_mode = WAL").fetchone() == ("wal",)
        assert VaultEngine(session).mint_or_reuse("PERSON", "Alice C1") == "[PERSON_1]"
        reader.execute("BEGIN")
        reader.execute("SELECT count(*) FROM entities").fetchone()
        assert VaultEngine(session).mint_or_reuse("PERSON", "Bob Uncheckpointed") == "[PERSON_2]"
        c1_db = profile.database.read_bytes()
        c1_wal = profile.database.with_name("vault.db-wal").read_bytes()
        c1_shm = profile.database.with_name("vault.db-shm").read_bytes()

    # Advance vault through checkpoint and rotate.
    with VaultStorage.open() as session:
        session.rotate()
        assert VaultEngine(session).mint_or_reuse("ORG", "Lakeview Gen2") == "[ORG_1]"
    pre_rotate_db = profile.database.read_bytes()

    # Restore C1 DB + uncheckpointed WAL snapshot against Gen2 enrollment -> must fail open & recover.
    profile.database.write_bytes(c1_db)
    profile.database.with_name("vault.db-wal").write_bytes(c1_wal)
    profile.database.with_name("vault.db-shm").write_bytes(c1_shm)
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Stale DB+WAL replay across rotation must fail open")
    with pytest.raises(VaultError), VaultStorage.recover():
        pytest.fail("Stale DB+WAL replay across rotation must fail recover")

    # Even valid DB from before an unrelated commit mismatch must fail recover().
    for sidecar in storage._sidecars(profile.database):
        if sidecar.exists():
            sidecar.unlink()
    profile.database.write_bytes(pre_rotate_db)
    with _sqlite(profile.database) as db:
        db.execute("UPDATE vault_state SET commit_id = ? WHERE singleton = 1", ("0" * 32,))
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Mismatched commit ID must fail open")
    with pytest.raises(VaultError), VaultStorage.recover():
        pytest.fail("Mismatched commit ID must fail recover")

    VaultStorage.fence_rollback()
    VaultStorage.fence_rollback()  # Idempotent when already declared.
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Declared rollback fence must block open")


def test_hardlinked_vault_artifacts_and_concurrent_process_open_fail_closed(
    profile: _Profile, tmp_path: Path
) -> None:
    with VaultStorage.initialize() as session:
        _seed(session)

    # Hardlink vault.db from a sibling file (st_nlink > 1) -> _check_private must fail closed.
    decoy = profile.directory / "hardlink-alias.sqlite3"
    os.link(profile.database, decoy)
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Hardlinked vault database must be rejected by _check_private")
    decoy.unlink()

    if os.name != "nt":
        profile.database.chmod(0o644)
        with pytest.raises(VaultError), VaultStorage.open():
            pytest.fail("Group/world-readable vault database must fail closed")
        profile.database.chmod(0o600)

    # Concurrent second process invoking VaultStorage.open() fails closed with empty stdio.
    contender = """
import sys
from pathlib import Path
from unittest.mock import patch
from cloakroom.errors import VaultError
from cloakroom.vault import _keychain, storage
from cloakroom.vault.storage import VaultStorage

class _Stub:
    def get_password(self, s, u): return None
    def set_password(self, s, u, p): pass
    def delete_password(self, s, u): pass

with patch.object(storage, "_profile_directory", return_value=Path(sys.argv[1])), patch.object(
    _keychain, "_native_backend", return_value=_Stub()
):
    try:
        with VaultStorage.open():
            raise SystemExit(1)
    except VaultError:
        raise SystemExit(19) from None
"""
    with VaultStorage.open():
        result = subprocess.run(
            [sys.executable, "-B", "-c", contender, str(profile.directory)],
            capture_output=True,
            timeout=15,
            check=False,
        )
    assert result.returncode == 19
    assert result.stdout == result.stderr == b""


def test_keychain_readback_mismatch_envelope_enrollment_and_platform_guards(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Readback mismatch on set_password & no-op delete_password leave keychain.pending fence.
    class CorruptingKeychain(_TestKeychain):
        def __init__(self) -> None:
            super().__init__()
            self.corrupt_next_set = False
            self.noop_delete = False

        def set_password(self, service: str, username: str, password: str) -> None:
            if self.corrupt_next_set:
                super().set_password(service, username, password[:-1] + "0")
                return
            super().set_password(service, username, password)

        def delete_password(self, service: str, username: str) -> None:
            if self.noop_delete:
                return
            super().delete_password(service, username)

    dir_set = profile.directory.parent / "bad-set"
    kc_set = CorruptingKeychain()
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: dir_set)
        patch.setattr(_keychain, "_native_backend", lambda: kc_set)
        kc_set.corrupt_next_set = True
        with pytest.raises(VaultError), VaultStorage.initialize():
            pytest.fail("Write readback mismatch must fail closed")
        assert (dir_set / "keychain.pending").is_file()

    dir_del = profile.directory.parent / "bad-del"
    kc_del = CorruptingKeychain()
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: dir_del)
        patch.setattr(_keychain, "_native_backend", lambda: kc_del)
        with VaultStorage.initialize() as session:
            _seed(session)
            kc_del.noop_delete = True
            with pytest.raises(VaultError):
                session.wipe()
        assert (dir_del / "keychain.pending").is_file()

    # Identical data keys, noncanonical master material, and tampered enrollment fail closed.
    with VaultStorage.initialize() as session:
        _seed(session)
    saved_enrollment = profile.keychain.entries[storage._ENROLLMENT]
    account = profile.enrollment.master_id + ":master"
    master = profile.keychain.entries[account]
    with pytest.raises(VaultError):
        storage._key_material(bytes(64), bytes(_envelope._WRAPPED_SIZE))
    profile.keychain.entries[account] = "A" + master[1:]
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Non-canonical uppercase hex key must be rejected")
    profile.keychain.entries[account] = master

    tampered = json.loads(saved_enrollment)
    vault_id = tampered["vault_id"]
    tampered["unexpected"] = True
    profile.keychain.entries[storage._ENROLLMENT] = json.dumps(tampered)
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Extra fields in enrollment record must fail validation")
    profile.keychain.entries[storage._ENROLLMENT] = (
        f'{{"version":1,"vault_id":"{vault_id}","vault_id":"0"}}'
    )
    with pytest.raises(VaultError), VaultStorage.open():
        pytest.fail("Duplicate JSON keys in enrollment record must fail validation")
    profile.keychain.entries[storage._ENROLLMENT] = saved_enrollment

    # 3. Concurrent keychain worker exclusion and expired deadline fail closed.
    lock_file = profile.directory / "worker-test.lock"
    with open(lock_file, "wb") as dummy:
        marker = profile.directory / "worker.pending"
        kc_busy = _keychain._Keychain(dummy, marker)
        entered = Event()
        release = Event()

        def wait_set(_account: str, _value: str) -> None:
            entered.set()
            release.wait(timeout=5)

        profile.keychain.before_set = wait_set

        def slow_write() -> None:
            with suppress(VaultError):
                kc_busy.set("k", "v", deadline=monotonic() + 5.0)

        with monkeypatch.context() as patch:
            patch.setattr(_keychain, "_native_backend", lambda: profile.keychain)
            thread = Thread(target=slow_write)
            thread.start()
            try:
                assert entered.wait(timeout=2)
                with pytest.raises(VaultError):
                    kc_busy.get("k", deadline=monotonic() + 1.0)
                with pytest.raises(VaultError):
                    kc_busy.get("k", deadline=monotonic() - 1.0)
            finally:
                release.set()
                thread.join(timeout=5)
                kc_busy.close()
                profile.keychain.before_set = None
                if marker.exists():
                    marker.unlink()


def test_native_backend_enforces_darwin_and_windows_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", "darwin")
        patch.setenv("KEYCHAIN_PATH", "/tmp/unapproved.keychain")
        with pytest.raises(VaultError):
            _keychain._native_backend()
        patch.setattr(sys, "platform", "plan9")
        with pytest.raises(VaultError):
            _keychain._native_backend()

    def _wrong_account(*_args: object) -> dict[str, object]:
        return {
            "UserName": "wrong-account",
            "Persist": 2,
            "CredentialBlob": "abc".encode("utf-16-le"),
        }

    def _denied(*_args: object) -> object:
        raise OSError("denied")

    fake_cred = SimpleNamespace(
        CRED_TYPE_GENERIC=1,
        CRED_PERSIST_LOCAL_MACHINE=2,
        CredRead=_wrong_account,
        CredWrite=lambda *_args: None,
        CredDelete=lambda *_args: None,
    )
    with monkeypatch.context() as patch:
        patch.setattr(_keychain, "import_module", lambda _name: fake_cred)
        with pytest.raises(VaultError):
            _keychain._WindowsBackend().get_password(_keychain._SERVICE, "expected")
        fake_cred.CredRead = _denied
        with pytest.raises(OSError):
            _keychain._WindowsBackend().get_password(_keychain._SERVICE, "expected")


def test_external_sqlite_write_lock_contention_burns_reservation_and_recovers(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    with VaultStorage.initialize() as session:
        monkeypatch.setattr(storage, "_BUSY_TIMEOUT", 0.05)
        blocker = sqlite3.connect(profile.database, timeout=0.05, isolation_level=None)
        try:
            blocker.execute("BEGIN IMMEDIATE")
            with pytest.raises(VaultError):
                VaultEngine(session).mint_or_reuse("PERSON", "Contended Alice")
            # Failed mint closed session keys immediately even after external lock releases.
            blocker.execute("ROLLBACK")
        finally:
            blocker.close()
        with pytest.raises(VaultError):
            VaultEngine(session).mint_or_reuse("PERSON", "After contention")

    assert profile.enrollment.pending_commit is not None
    assert profile.enrollment.token_floors == {"PERSON": 1}
    assert profile.enrollment.nonce_floor == 1
    with VaultStorage.recover() as recovered:
        assert VaultEngine(recovered).mint_or_reuse("PERSON", "Contended Alice") == "[PERSON_2]"
    assert profile.enrollment.nonce_floor == 2


def test_restore_enforces_snapshot_byte_occurrence_and_token_limits(
    profile: _Profile,
) -> None:
    with VaultStorage.initialize() as session:
        large = "x" * 600_000
        session.store_entity(
            "PERSON", 1, canonical=b"large-1", restore_value=json.dumps(large).encode("utf-8")
        )
        session.store_entity(
            "PERSON", 2, canonical=b"large-2", restore_value=json.dumps(large).encode("utf-8")
        )
        engine = VaultEngine(session)

        # Cumulative distinct tokens > _MAX_VALUE_BYTES fails closed in _restore_snapshot.
        assert engine.restore({"a": "[PERSON_1]", "b": "[PERSON_2]"}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        # Repeated single token > _MAX_VALUE_BYTES fails closed in _Restoration.replace.
        assert engine.restore({"a": "[PERSON_1]", "b": "[PERSON_1]"}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        # Occurrence limit (> 4096) and distinct token limit (> 1024) fail closed cleanly.
        assert engine.restore({"many": ["[PERSON_1]"] * 4_097}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        many_tokens = [f"[PERSON_{i}]" for i in range(1, 1_026)]
        assert engine.restore({"tokens": many_tokens}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )

        # Valid restore returns active generation; retired or closed session returns False/VAULT_UNAVAILABLE.
        ok = _restore(engine, {"ok": "[PERSON_1]"})
        assert ok.vault_generation_id is not None and engine.is_current_generation(
            ok.vault_generation_id
        )
        assert not engine.is_current_generation("0" * 32)
    assert not engine.is_current_generation(ok.vault_generation_id)
    assert engine.restore({"ok": "[PERSON_1]"}) == BlockedRestore(
        RestoreBlockReason.VAULT_UNAVAILABLE
    )


def test_canonicalization_alias_conflicts_and_lossless_restoration_adversarial(
    profile: _Profile,
) -> None:
    # Aliases whose canonical spellings collapse under normalize_entity must be rejected.
    with pytest.raises(VaultError):
        Canonicalizer(
            [
                GazetteerAlias(
                    entity="PERSON", canonical="Dr. Alice Example", variants=["A. Example"]
                ),
                GazetteerAlias(entity="PERSON", canonical="alice   example", variants=["Alice E."]),
            ]
        )

    aliases = (
        GazetteerAlias(entity="AMOUNT", canonical="INR", variants=["₹", "Rs."]),
        GazetteerAlias(entity="DATE", canonical="2026-11-29", variants=["29 Nov 2026"]),
        GazetteerAlias(entity="QUANTITY", canonical="kg", variants=["kilograms"]),
    )
    canonicalizer = Canonicalizer(aliases)
    assert (
        canonicalizer.prepare("AMOUNT", "₹ 12.50")[0]
        == canonicalizer.prepare("AMOUNT", b"12.50", measure="INR")[0]
    )
    assert (
        canonicalizer.prepare("AMOUNT", b"1.50e+2", measure="USD")[0]
        == canonicalizer.prepare("AMOUNT", "USD +0150.00")[0]
    )
    assert (
        canonicalizer.prepare("AMOUNT", b"-0.00", measure="USD")[0]
        == canonicalizer.prepare("AMOUNT", b"0.0", measure="USD")[0]
    )
    assert (
        canonicalizer.prepare("AMOUNT", b"-0.00", measure="USD")[1]
        != canonicalizer.prepare("AMOUNT", b"0.0", measure="USD")[1]
    )
    assert (
        canonicalizer.prepare("DATE", "29 Nov 2026")[0]
        == canonicalizer.prepare("DATE", "29/11/2026", date_format="%d/%m/%Y")[0]
    )

    bad_calls: tuple[Callable[[], object], ...] = (
        lambda: canonicalizer.prepare("AMOUNT", b"NaN", measure="USD"),
        lambda: canonicalizer.prepare("AMOUNT", "USD Infinity"),
        lambda: canonicalizer.prepare("AMOUNT", "1e10001", measure="USD"),
        lambda: canonicalizer.prepare("AMOUNT", "1" + "0" * 128, measure="USD"),
        lambda: canonicalizer.prepare("AMOUNT", True, measure="USD"),
        lambda: canonicalizer.prepare("AMOUNT", 12.5, measure="USD"),  # type: ignore[arg-type]
        lambda: canonicalizer.prepare("QUANTITY", "10 kg", measure=""),
        lambda: canonicalizer.prepare("DATE", "2026-11-29", date_format="%Y-%m"),
        lambda: canonicalizer.prepare("DATE", "2026-11-29", date_format="%Y-%m-%d %Y"),
        lambda: canonicalizer.prepare("DATE", "29-11-26", date_format="%d-%m-%y"),
        lambda: canonicalizer.prepare("PERSON", "Alice", identity_scope=""),
        lambda: canonicalizer.prepare("PERSON", "Alice\ud800"),
    )
    for bad_call in bad_calls:
        with pytest.raises(VaultError):
            bad_call()

    with VaultStorage.initialize() as session:
        engine = VaultEngine(session, aliases=aliases)
        amt = engine.mint_or_reuse("AMOUNT", b"150.00", measure="USD")
        amt_neg_zero = engine.mint_or_reuse("AMOUNT", b"-0.00", measure="USD")
        amt_pos_zero = engine.mint_or_reuse("AMOUNT", b"0.0", measure="USD")
        assert amt_neg_zero != amt_pos_zero
        assert engine.mint_or_reuse("ACCT", "\u0661\u0662-\u0663\u0664") == "[ACCT_1]"
        assert engine.mint_or_reuse("ACCT", "²²") != "[ACCT_1]"

        empty = _restore(engine, {})
        assert empty.restored_arguments == b"{}"
        assert not empty.contains_identifier_tier
        assert empty.used_placeholders == ()

        mixed = _restore(
            engine,
            {
                "flag": True,
                "nothing": None,
                "count": 42,
                "amount": amt,
                "note": f"Paid {amt} in \u20b9",
                "neg_zero": amt_neg_zero,
                "pos_zero": amt_pos_zero,
            },
        )
        assert mixed.restored_arguments == (
            b'{"amount":150.00,"count":42,"flag":true,"neg_zero":-0.00,'
            b'"note":"Paid 150.00 in \xe2\x82\xb9","nothing":null,"pos_zero":0.0}'
        )
        assert not mixed.contains_identifier_tier

        for non_object in (["[ACCT_1]"], "[ACCT_1]", None):
            assert engine.restore(non_object) == BlockedRestore(
                RestoreBlockReason.INVALID_PLACEHOLDER
            )

        def failing_validator(_raw: bytes) -> bool:
            raise RuntimeError(_PRIVATE)

        assert engine.restore({"amount": amt}, validate_arguments=failing_validator) == (
            BlockedRestore(RestoreBlockReason.INVALID_PLACEHOLDER)
        )


def test_private_directory_and_dacl_enforcement_fail_closed(
    profile: _Profile, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A plain inherited directory without private permissions must fail closed before enrollment.
    plain_dir = tmp_path / "plain-dir"
    plain_dir.mkdir()
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: plain_dir)
        with pytest.raises(VaultError), VaultStorage.initialize():
            pytest.fail("Pre-existing non-private directory must fail closed")
    assert profile.keychain.entries == {}

    if sys.platform == "win32":
        from importlib import import_module

        security = import_module("win32security")
        ntcon = import_module("ntsecuritycon")
        with VaultStorage.initialize() as session:
            _seed(session)

        # Granting an extra ACE on vault.db or unprotecting directory DACL fails _check_private.
        user_sid = _owner._windows_sid()
        world_sid = security.ConvertStringSidToSid("S-1-1-0")
        descriptor = security.GetNamedSecurityInfo(
            str(profile.database),
            security.SE_FILE_OBJECT,
            security.DACL_SECURITY_INFORMATION,
        )
        original_dacl = descriptor.GetSecurityDescriptorDacl()
        added_dacl = security.ACL()
        added_dacl.AddAccessAllowedAce(security.ACL_REVISION, ntcon.FILE_GENERIC_READ, user_sid)
        added_dacl.AddAccessAllowedAce(security.ACL_REVISION, ntcon.FILE_GENERIC_READ, world_sid)
        try:
            security.SetNamedSecurityInfo(
                str(profile.database),
                security.SE_FILE_OBJECT,
                security.DACL_SECURITY_INFORMATION,
                None,
                None,
                added_dacl,
                None,
            )
            with pytest.raises(VaultError), VaultStorage.open():
                pytest.fail("Multi-ACE database DACL must fail closed")
        finally:
            security.SetNamedSecurityInfo(
                str(profile.database),
                security.SE_FILE_OBJECT,
                security.DACL_SECURITY_INFORMATION,
                None,
                None,
                original_dacl,
                None,
            )

        dir_desc = security.GetNamedSecurityInfo(
            str(profile.directory),
            security.SE_FILE_OBJECT,
            security.DACL_SECURITY_INFORMATION,
        )
        dir_dacl = dir_desc.GetSecurityDescriptorDacl()
        try:
            security.SetNamedSecurityInfo(
                str(profile.directory),
                security.SE_FILE_OBJECT,
                security.DACL_SECURITY_INFORMATION | security.UNPROTECTED_DACL_SECURITY_INFORMATION,
                None,
                None,
                dir_dacl,
                None,
            )
            with pytest.raises(VaultError), VaultStorage.open():
                pytest.fail("Unprotected directory DACL must fail closed")
        finally:
            security.SetNamedSecurityInfo(
                str(profile.directory),
                security.SE_FILE_OBJECT,
                security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
                None,
                None,
                dir_dacl,
                None,
            )


def test_interrupted_pre_write_init_recovers_while_ambiguous_and_enrolled_stay_fenced(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Slow initial keychain read + pre-mutation _set_enrollment failure never wedge uninitialized profile.
    def fail_before_keychain_write(*_args: object) -> NoReturn:
        raise VaultError()

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_set_enrollment", fail_before_keychain_write)
        with pytest.raises(VaultError), VaultStorage.initialize():
            pytest.fail("Pre-mutation initialization failure must fail cleanly")
    assert not (profile.directory / "enrollment.registered").exists()
    assert not (profile.directory / "keychain.pending").exists()

    # Slow initial get exceeding shared timeout must not starve _initialize's own budget.
    real_get = _keychain._Keychain.get
    now = 0.0

    def fake_monotonic() -> float:
        return now

    def slow_get(kc: _keychain._Keychain, account: str, *, deadline: float) -> str | None:
        nonlocal now
        value = real_get(kc, account, deadline=deadline)
        if account == storage._ENROLLMENT and value is None:
            now += 10.0
        return value

    with monkeypatch.context() as patch:
        patch.setattr(_keychain._Keychain, "get", slow_get)
        patch.setattr(storage, "monotonic", fake_monotonic)
        patch.setattr(_keychain, "monotonic", fake_monotonic)
        with VaultStorage.initialize() as session:
            assert VaultEngine(session).mint_or_reuse("PERSON", "Alice Clean") == "[PERSON_1]"

    # 2. Ambiguous native write leaving keychain.pending keeps enrollment.registered strictly fenced.
    dir_ambig = profile.directory.parent / "ambig-init"
    kc_ambig = _TestKeychain()

    def _deny_write(*_args: str) -> None:
        raise PermissionError(_PRIVATE)

    kc_ambig.before_set = _deny_write
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: dir_ambig)
        patch.setattr(_keychain, "_native_backend", lambda: kc_ambig)
        with pytest.raises(VaultError), VaultStorage.initialize():
            pytest.fail("Native keychain write failure must remain fenced")
        assert (dir_ambig / "enrollment.registered").is_file()
        assert (dir_ambig / "keychain.pending").is_file()
        kc_ambig.before_set = None
        for mode_fn in (VaultStorage.initialize, VaultStorage.open, VaultStorage.recover):
            with pytest.raises(VaultError), mode_fn():
                pytest.fail("Ambiguous persisted init state must stay fenced")

    # 3. Orphaned enrollment.registered without keychain enrollment still blocks unsafe re-enrollment.
    dir_lost = profile.directory.parent / "lost-init"
    kc_lost = _TestKeychain()
    with monkeypatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: dir_lost)
        patch.setattr(_keychain, "_native_backend", lambda: kc_lost)
        _owner._create_private_directory(dir_lost)
        _keychain._create_fence(dir_lost / "enrollment.registered")
        for mode_fn in (VaultStorage.initialize, VaultStorage.open, VaultStorage.recover):
            with pytest.raises(VaultError), mode_fn():
                pytest.fail("Ambiguous stranded enrollment.registered must stay fenced")


def test_post_write_marker_removal_init_failure_preserves_registration_fence(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Directory fsync failure after confirmed keychain write and marker removal keeps fence & recovers.
    dir_sync = profile.directory.parent / "post-write-sync"
    kc_sync = _TestKeychain()
    real_sync = _keychain._sync_directory

    def fail_post_unlink_sync(directory: Path) -> None:
        if (
            directory == dir_sync
            and storage._ENROLLMENT in kc_sync.entries
            and (dir_sync / "enrollment.registered").exists()
            and not (dir_sync / "keychain.pending").exists()
        ):
            raise OSError(_PRIVATE)
        real_sync(directory)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: dir_sync)
        patch.setattr(_keychain, "_native_backend", lambda: kc_sync)
        with monkeypatch.context() as fault_patch:
            fault_patch.setattr(_keychain, "_sync_directory", fail_post_unlink_sync)
            fault_patch.setattr(storage, "_sync_directory", fail_post_unlink_sync)
            with pytest.raises(VaultError) as err, VaultStorage.initialize():
                pytest.fail("Post-unlink directory sync failure must fail closed")
        assert _PRIVATE not in "".join(traceback.format_exception(err.value))
        assert err.value.__context__ is None
        assert storage._ENROLLMENT in kc_sync.entries
        assert not (dir_sync / "keychain.pending").exists()
        assert (dir_sync / "enrollment.registered").is_file()
        for blocked in (VaultStorage.initialize, VaultStorage.open):
            with pytest.raises(VaultError), blocked():
                pytest.fail("Confirmed pending enrollment must remain fenced from initialize/open")
        with VaultStorage.recover() as recovered:
            assert VaultEngine(recovered).mint_or_reuse("PERSON", "Alice PostSync") == "[PERSON_1]"

    # 2. If keychain enrollment disappears after post-unlink failure, preserved fence still blocks re-init.
    dir_rollback = profile.directory.parent / "post-write-rollback"
    kc_rollback = _TestKeychain()

    def fail_rollback_sync(directory: Path) -> None:
        if (
            directory == dir_rollback
            and storage._ENROLLMENT in kc_rollback.entries
            and (dir_rollback / "enrollment.registered").exists()
            and not (dir_rollback / "keychain.pending").exists()
        ):
            raise OSError(_PRIVATE)
        real_sync(directory)

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: dir_rollback)
        patch.setattr(_keychain, "_native_backend", lambda: kc_rollback)
        with monkeypatch.context() as fault_patch:
            fault_patch.setattr(_keychain, "_sync_directory", fail_rollback_sync)
            fault_patch.setattr(storage, "_sync_directory", fail_rollback_sync)
            with pytest.raises(VaultError), VaultStorage.initialize():
                pytest.fail("Post-unlink failure must preserve registration fence")
        assert (dir_rollback / "enrollment.registered").is_file()
        assert not (dir_rollback / "keychain.pending").exists()
        kc_rollback.entries.clear()
        for mode_fn in (VaultStorage.initialize, VaultStorage.open, VaultStorage.recover):
            with pytest.raises(VaultError), mode_fn():
                pytest.fail(
                    "Preserved enrollment.registered must block re-enrollment after rollback"
                )

    # 3. BaseException raised after confirmed _set_enrollment and marker unlink preserves fence.
    dir_interrupt = profile.directory.parent / "post-write-interrupt"
    kc_interrupt = _TestKeychain()
    real_set_enrollment = storage._set_enrollment

    def raise_after_confirm(
        kc: _keychain._Keychain, enrollment: storage._Enrollment, deadline: float
    ) -> None:
        real_set_enrollment(kc, enrollment, deadline)
        assert storage._ENROLLMENT in kc_interrupt.entries
        assert not (dir_interrupt / "keychain.pending").exists()
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: dir_interrupt)
        patch.setattr(_keychain, "_native_backend", lambda: kc_interrupt)
        with monkeypatch.context() as fault_patch:
            fault_patch.setattr(storage, "_set_enrollment", raise_after_confirm)
            with pytest.raises(KeyboardInterrupt), VaultStorage.initialize():
                pytest.fail("Interrupted post-confirmation initialization must abort")
        assert not (dir_interrupt / "keychain.pending").exists()
        assert (dir_interrupt / "enrollment.registered").is_file()
        expected_vault_id = storage._Enrollment.model_validate_json(
            kc_interrupt.entries[storage._ENROLLMENT]
        ).vault_id
        for blocked in (VaultStorage.initialize, VaultStorage.open):
            with pytest.raises(VaultError), blocked():
                pytest.fail("Interrupted enrollment cannot re-initialize or open unrecovered")
        with VaultStorage.recover() as recovered:
            assert recovered._enrollment.vault_id == expected_vault_id
            assert VaultEngine(recovered).mint_or_reuse("PERSON", "Alice Interrupt") == "[PERSON_1]"

    # 4. Pre-mutation deadline expiration inside _Keychain._change positively establishes no mutation and recovers.
    dir_pre = profile.directory.parent / "pre-change-deadline"
    kc_pre = _TestKeychain()
    now = 0.0
    real_ensure = storage._ensure_deadline

    def fake_monotonic() -> float:
        return now

    def expire_before_change(deadline: float) -> None:
        nonlocal now
        real_ensure(deadline)
        if (dir_pre / "enrollment.registered").exists():
            now = 10.0

    with monkeypatch.context() as patch:
        patch.setattr(storage, "_profile_directory", lambda: dir_pre)
        patch.setattr(_keychain, "_native_backend", lambda: kc_pre)
        with monkeypatch.context() as clock_patch:
            clock_patch.setattr(storage, "monotonic", fake_monotonic)
            clock_patch.setattr(_keychain, "monotonic", fake_monotonic)
            clock_patch.setattr(storage, "_ensure_deadline", expire_before_change)
            with pytest.raises(VaultError), VaultStorage.initialize():
                pytest.fail("Expired pre-mutation deadline in _Keychain._change must fail")
        assert kc_pre.entries == {}
        assert not (dir_pre / "keychain.pending").exists()
        assert not (dir_pre / "enrollment.registered").exists()
        with VaultStorage.initialize() as recovered:
            assert (
                VaultEngine(recovered).mint_or_reuse("PERSON", "Alice CleanRetry") == "[PERSON_1]"
            )


def test_restore_representation_validation_classification_and_session_preservation(
    profile: _Profile, monkeypatch: pytest.MonkeyPatch
) -> None:
    with VaultStorage.initialize() as session:
        engine = VaultEngine(session)
        # Seed valid row at PERSON 1 and legacy malformed rows at PERSON 2 & PERSON 3.
        assert engine.mint_or_reuse("PERSON", "Alice Healthy") == "[PERSON_1]"
        with monkeypatch.context() as patch:
            patch.setattr(storage, "_validate_restore_representation", lambda *_a: None)
            session.store_entity("PERSON", 2, canonical=b"legacy-raw", restore_value=b"not-json")
            session.store_entity("PERSON", 3, canonical=b"legacy-num", restore_value=b"123")

        # Invalid caller restore representations fail closed before storage and preserve session keys.
        bad_representations: tuple[tuple[Entity, bytes], ...] = (
            ("PERSON", b"not-json"),
            ("PERSON", b"null"),
            ("PERSON", b"{}"),
            ("PERSON", b"123"),
            ("DATE", b"20261129"),
            ("PERSON", b'"Alice\\ud800"'),
        )
        for bad_entity, bad_rep in bad_representations:
            with pytest.raises(VaultError):
                session.mint_or_reuse(bad_entity, canonical=b"bad", restore_value=bad_rep)
        assert (
            _restore(engine, {"ok": "[PERSON_1]"}).restored_arguments == b'{"ok":"Alice Healthy"}'
        )

        # Corrupted non-JSON or wrong-type stored values classify as INVALID_PLACEHOLDER cleanly
        # without closing the live VaultStorage session.
        assert engine.restore({"x": "[PERSON_2]"}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        assert engine.restore({"x": "[PERSON_3]"}) == BlockedRestore(
            RestoreBlockReason.INVALID_PLACEHOLDER
        )
        assert (
            _restore(engine, {"ok": "[PERSON_1]"}).restored_arguments == b'{"ok":"Alice Healthy"}'
        )

        # Real authentication failure during snapshot read fences session keys and returns VAULT_UNAVAILABLE.
        with _sqlite(profile.database) as db:
            db.execute("UPDATE entities SET ciphertext = ? WHERE number = 1", (bytes(40),))
        assert engine.restore({"ok": "[PERSON_1]"}) == BlockedRestore(
            RestoreBlockReason.VAULT_UNAVAILABLE
        )
        with pytest.raises(VaultError):
            _read_local(session, "PERSON", 1)
