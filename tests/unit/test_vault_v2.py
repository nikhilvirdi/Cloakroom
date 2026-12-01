"""Contract tests for the envelope vault and session-scoped allocation."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import timedelta
from pathlib import Path
from time import time_ns

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from cloakroom.cloak import CloakEngine
from cloakroom.configuration.models import PrivacyPolicy
from cloakroom.contracts import CheckedJson, TripwireOutcome, Withheld
from cloakroom.errors import UnknownHandleError, VaultError
from cloakroom.ports import Confidentiality, HandleMetadata, Integrity, SinkClass, VaultPort
from cloakroom.vault import _envelope, _keychain, storage
from cloakroom.vault.engine import VaultEngine
from cloakroom.vault.storage import VaultStorage


class Keychain:
    def __init__(self) -> None:
        self.entries: dict[str, str] = {}

    def get_password(self, _service: str, username: str) -> str | None:
        return self.entries.get(username)

    def set_password(self, _service: str, username: str, password: str) -> None:
        self.entries[username] = password

    def delete_password(self, _service: str, username: str) -> None:
        del self.entries[username]

    @property
    def enrollment(self) -> storage._Enrollment:
        return storage._Enrollment.model_validate_json(self.entries[storage._ENROLLMENT])


@pytest.fixture
def profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Keychain]:
    folder = tmp_path / "vault"
    keychain = Keychain()
    monkeypatch.setattr(storage, "_profile_directory", lambda: folder)
    monkeypatch.setattr(_keychain, "_native_backend", lambda: keychain)
    return folder / "vault.db", keychain


@contextmanager
def connection(path: Path) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(path)) as db, db:
        yield db


def metadata(token: str, session: str, *, origin: str = "origin") -> HandleMetadata:
    return HandleMetadata(
        token,
        session,
        "EMAIL",
        Confidentiality.CONFIDENTIAL,
        Integrity.UNTRUSTED,
        origin,
        frozenset({SinkClass.LOCAL_CLOSED}),
    )


def issue(vault: VaultPort, session: str, value: str) -> str:
    plan = vault.preview_mints(session, max_entries=20, max_bytes=10_000)
    token = plan.mint_or_reuse("EMAIL", value)
    vault.materialize(plan, (metadata(token, session),))
    return token


def test_exact_atomic_issuance_rejects_foreign_and_stale_plans(
    profile: tuple[Path, Keychain],
) -> None:
    path, keychain = profile
    with VaultStorage.initialize() as storage_adapter:
        engine = VaultEngine(storage_adapter)
        vault: VaultPort = engine
        other: VaultPort = VaultEngine(storage_adapter)
        before = engine.current_state(), keychain.entries.copy()
        plan = vault.preview_mints("session-a", max_entries=20, max_bytes=10_000)
        token = plan.mint_or_reuse("EMAIL", "reader@example.test")
        assert (engine.current_state(), keychain.entries) == before
        with pytest.raises(UnknownHandleError):
            vault.validate_session_handles("session-a", [token])
        with pytest.raises(VaultError):
            other.materialize(plan, (metadata(token, "session-a"),))
        with pytest.raises(VaultError):
            vault.materialize(plan, (metadata(token, "session-b"),))
        assert (engine.current_state(), keychain.entries) == before
        with connection(path) as db:
            assert db.execute("SELECT COUNT(*) FROM entities").fetchone() == (0,)
            assert db.execute("SELECT COUNT(*) FROM issued_handles").fetchone() == (0,)

        stale = vault.preview_mints("session-a", max_entries=20, max_bytes=10_000)
        stale_token = stale.mint_or_reuse("EMAIL", "different@example.test")
        issued = issue(vault, "session-b", "reader@example.test")
        assert issued == stale_token
        with pytest.raises(VaultError):
            vault.materialize(stale, (metadata(stale_token, "session-a"),))
        with pytest.raises(UnknownHandleError):
            vault.validate_session_handles("session-a", [issued])
        assert vault.validate_session_handles("session-b", [issued]) == [
            metadata(issued, "session-b")
        ]

    with VaultStorage.open() as reopened:
        assert VaultEngine(reopened).validate_session_handles("session-b", [issued]) == [
            metadata(issued, "session-b")
        ]


def test_rewrap_changes_master_and_revision_without_rewriting_rows(
    profile: tuple[Path, Keychain],
) -> None:
    path, keychain = profile
    with VaultStorage.initialize() as active:
        vault = VaultEngine(active)
        token = issue(vault, "session", "reader@example.test")
        before = keychain.enrollment
        state = vault.current_state()
        with connection(path) as db:
            rows = db.execute("SELECT * FROM entities").fetchall()
            old_wrapper = db.execute("SELECT wrapped_keys FROM vault_state").fetchone()[0]
        old_master = bytes.fromhex(keychain.entries[before.master_id + ":master"])
        old_material = _envelope.unwrap(old_master, old_wrapper, storage._wrap_context(before))
        vault.rotate_keys()

        after = keychain.enrollment
        new_master = bytes.fromhex(keychain.entries[after.master_id + ":master"])
        assert before.master_id != after.master_id and old_master != new_master
        assert before.key_id == after.key_id
        assert before.master_id + ":master" not in keychain.entries
        assert vault.current_state() == (state[0], state[1] + 1)
        with connection(path) as db:
            assert db.execute("SELECT * FROM entities").fetchall() == rows
            new_wrapper = db.execute("SELECT wrapped_keys FROM vault_state").fetchone()[0]
        assert old_wrapper != new_wrapper
        assert (
            _envelope.unwrap(new_master, new_wrapper, storage._wrap_context(after)) == old_material
        )
        with pytest.raises(VaultError):
            _envelope.unwrap(old_master, new_wrapper, storage._wrap_context(after))

    with VaultStorage.open() as reopened:
        assert VaultEngine(reopened).validate_session_handles("session", [token])


@pytest.mark.parametrize("phase", ["before_commit", "after_commit"])
def test_master_rewrap_recovers_with_existing_rows_and_handles(
    profile: tuple[Path, Keychain], monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    path, keychain = profile
    with VaultStorage.initialize() as active:
        vault = VaultEngine(active)
        token = issue(vault, "session", "reader@example.test")
        source = keychain.enrollment
        state = vault.current_state()
        with connection(path) as db:
            rows = db.execute("SELECT * FROM entities").fetchall()

        def interrupt(*args: object, **kwargs: object) -> None:
            raise VaultError()

        with monkeypatch.context() as patch:
            if phase == "before_commit":
                patch.setattr(storage, "_write_commit", interrupt)
            else:
                patch.setattr(_keychain._Keychain, "delete", interrupt)
            with pytest.raises(VaultError):
                vault.rotate_keys()
        assert keychain.enrollment.pending_commit is not None
    with VaultStorage.recover() as recovered:
        engine = VaultEngine(recovered)
        assert engine.current_state() == (state[0], state[1] + 1)
        assert engine.validate_session_handles("session", [token]) == [metadata(token, "session")]
        assert source.master_id + ":master" not in keychain.entries
        assert keychain.enrollment.key_id == source.key_id
        with connection(path) as db:
            assert db.execute("SELECT * FROM entities").fetchall() == rows


def test_backup_is_authenticated_and_contains_a_consistent_recovery_image(
    profile: tuple[Path, Keychain],
) -> None:
    _, keychain = profile
    with VaultStorage.initialize() as active:
        vault = VaultEngine(active)
        token = issue(vault, "session", "reader@example.test")
        passphrase = "test recovery phrase"
        encrypted = vault.export_backup(passphrase)
        assert encrypted != vault.export_backup(passphrase)
        assert b"SQLite format" not in encrypted
        assert b"reader@example.test" not in encrypted
        with pytest.raises(VaultError):
            vault.export_backup(" ")

    prefix = len(_envelope._BACKUP_FORMAT)
    header_size = prefix + 16 + 12
    salt = encrypted[prefix : prefix + 16]
    nonce = encrypted[prefix + 16 : header_size]

    def derive(phrase: str) -> bytes:
        return Argon2id(salt=salt, length=32, iterations=3, lanes=4, memory_cost=65_536).derive(
            phrase.encode()
        )

    ciphertext = encrypted[header_size:]
    key = derive(passphrase)
    with pytest.raises(InvalidTag):
        AESGCM(derive("different test phrase")).decrypt(nonce, ciphertext, encrypted[:header_size])
    with pytest.raises(InvalidTag):
        AESGCM(key).decrypt(
            nonce, ciphertext[:-1] + bytes([ciphertext[-1] ^ 1]), encrypted[:header_size]
        )
    clear = AESGCM(key).decrypt(nonce, ciphertext, encrypted[:header_size])
    offset = 0
    fields = []
    while offset < len(clear):
        size = int.from_bytes(clear[offset : offset + 4], "big")
        fields.append(clear[offset + 4 : offset + 4 + size])
        offset += size + 4
    enrollment, data_keys, image = fields
    recovered = storage._Enrollment.model_validate_json(enrollment)
    assert recovered == keychain.enrollment
    assert len(data_keys) == 64 and data_keys[:32] != data_keys[32:]
    assert (
        bytes.fromhex(keychain.entries[keychain.enrollment.master_id + ":master"]) not in data_keys
    )
    with closing(sqlite3.connect(":memory:")) as db:
        db.deserialize(image)
        wrapper = db.execute("SELECT wrapped_keys FROM vault_state").fetchone()[0]
        keys = storage._key_material(data_keys, wrapper)
        storage._check_inventory(db, recovered, storage._read_commit(db, keys, recovered))
        row = storage._parse_row(db.execute(f"SELECT {storage._COLUMNS} FROM entities").fetchone())
        assert storage._decrypt(keys, recovered, row)[1] == b'"reader@example.test"'
        saved = db.execute("SELECT session_id, entity_type, number FROM issued_handles").fetchone()
        assert token == "[EMAIL_1]" and saved == ("session", "EMAIL", 1)
    assert b"reader@example.test" not in image


def test_rejected_publication_preserves_enrollment_mappings_and_issuance(
    profile: tuple[Path, Keychain],
) -> None:
    path, keychain = profile
    with VaultStorage.initialize() as active:
        vault = VaultEngine(active)
        engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
        before = vault.current_state(), dict(keychain.entries)
        result = engine.publish(
            {"to": "reader@example.test", "cc": "editor@example.test"},
            tripwire=lambda _: TripwireOutcome.HIT,
            session_id="review",
            origin_entry_id="source",
        )
        assert isinstance(result, Withheld)
        assert (vault.current_state(), keychain.entries) == before
    with VaultStorage.open(), connection(path) as db:
        for table in ("entities", "issued_handles"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,)


def test_interrupted_publication_recovers_without_partial_session_issuance(
    profile: tuple[Path, Keychain], monkeypatch: pytest.MonkeyPatch
) -> None:
    path, keychain = profile
    with VaultStorage.initialize() as active:
        engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=VaultEngine(active))

        def interrupt(*args: object) -> None:
            raise VaultError()

        with monkeypatch.context() as patch:
            patch.setattr(storage, "_write_commit", interrupt)
            result = engine.publish(
                {"to": "reader@example.test", "cc": "editor@example.test"},
                session_id="review",
                origin_entry_id="source",
            )
        assert isinstance(result, Withheld)
        assert keychain.enrollment.pending_commit is not None
    with VaultStorage.recover() as recovered, connection(path) as db:
        assert db.execute("SELECT COUNT(*) FROM entities").fetchone() == (0,)
        assert db.execute("SELECT COUNT(*) FROM issued_handles").fetchone() == (0,)
        assert issue(VaultEngine(recovered), "review", "editor@example.test") == "[EMAIL_3]"


@pytest.mark.parametrize("limit", ["rows", "bytes"])
def test_full_inventory_still_accepts_unrelated_publications(
    profile: tuple[Path, Keychain], monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    path, keychain = profile
    value = "reader@example.test"
    with VaultStorage.initialize() as active:
        vault = VaultEngine(active)
        engine = CloakEngine(privacy_policy=PrivacyPolicy(), pseudonymiser=vault)
        vault.mint_or_reuse("EMAIL", value)
        with connection(path) as db:
            size = db.execute("SELECT length(ciphertext) - 24 FROM entities").fetchone()[0]
        if limit == "rows":
            monkeypatch.setattr(storage, "_MAX_ENTRIES", 2)
        else:
            monkeypatch.setattr(storage, "_MAX_INVENTORY_BYTES", 2 * size)
        assert vault.mint_or_reuse("EMAIL", "editor@example.test") == "[EMAIL_2]"
        before = vault.current_state(), keychain.entries.copy()
        with pytest.raises(VaultError):
            vault.mint_or_reuse("EMAIL", "writer@example.test")
        assert isinstance(
            engine.publish({"to": "writer@example.test"}, session_id="review", origin_entry_id="s"),
            Withheld,
        )
        assert (vault.current_state(), keychain.entries) == before
        assert isinstance(
            engine.publish({"status": "ready"}, session_id="review", origin_entry_id="s"),
            CheckedJson,
        )


def test_purge_erases_old_envelope_and_keeps_newer_handle_authority(
    profile: tuple[Path, Keychain],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, keychain = profile
    now = time_ns()
    with VaultStorage.initialize() as active:
        vault = VaultEngine(active)
        with monkeypatch.context() as patch:
            patch.setattr(storage, "time_ns", lambda: now - 3_600_000_000_000)
            old = issue(vault, "session", "old@example.test")
        recent = issue(vault, "session", "recent@example.test")
        original = keychain.enrollment
        with connection(path) as db:
            old_ciphertext = db.execute(
                "SELECT ciphertext FROM entities WHERE number=2"
            ).fetchone()[0]
        assert vault.purge_older_than(timedelta(minutes=10)) == 1
        assert vault.purge_older_than(timedelta(minutes=10)) == 0
        assert original.master_id + ":master" not in keychain.entries
        with pytest.raises(UnknownHandleError):
            vault.validate_session_handles("session", [old])
        assert vault.validate_session_handles("session", [recent]) == [metadata(recent, "session")]
        with connection(path) as db:
            assert db.execute("SELECT number FROM entities").fetchall() == [(2,)]
            assert db.execute("SELECT ciphertext FROM entities").fetchone() != (old_ciphertext,)
            assert db.execute("PRAGMA freelist_count").fetchone() == (0,)
        assert issue(vault, "session", "another@example.test") == "[EMAIL_3]"


def test_unknown_handle_limit_emits_one_static_alert(profile: tuple[Path, Keychain]) -> None:
    alerts: list[bool] = []
    with VaultStorage.initialize() as active:
        vault = VaultEngine(active, on_unknown_handles=lambda: alerts.append(True))
        real = issue(vault, "session", "reader@example.test")
        assert vault.validate_session_handles("session", [real])
        for _ in range(8):
            with pytest.raises(UnknownHandleError, match=r"^Unknown handle\.$"):
                vault.validate_session_handles("wrong-session", [real])
        with pytest.raises(UnknownHandleError):
            vault.validate_session_handles("wrong-session", [real])
        assert alerts == [True]
        assert vault.validate_session_handles("session", [real])
