"""Local encrypted SQLite storage for one enrolled vault profile."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Collection, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
from hmac import compare_digest, digest
from pathlib import Path
from secrets import token_bytes
from threading import Lock
from time import monotonic
from typing import Annotated, Literal, Self, cast, get_args
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from cloakroom.canonical import _Number, canonical_object, parse_lossless_json, render_lossless_json
from cloakroom.configuration.models import Entity
from cloakroom.errors import PolicyError, VaultError
from cloakroom.vault._keychain import _KEYCHAIN_TIMEOUT, _create_fence, _Keychain, _sync_directory
from cloakroom.vault._owner import _check_private, _profile_directory, _take_owner

_SCHEMA_VERSION = 1
_RECORD_VERSION = 1
_MAX_NUMBER = (1 << 63) - 1
_MAX_LEASE = (1 << 31) - 1
_MAX_VALUE_BYTES = 1_048_576
_BUSY_TIMEOUT = 1.0
_MAINTENANCE_TIMEOUT = 30.0
_ENTITIES = frozenset(get_args(Entity))
_ANALYTICAL = frozenset({"AMOUNT", "DATE", "QUANTITY"})
_ENROLLMENT = "default:enrollment"
_EMPTY_ROOT = sha256(b"cloakroom.vault.inventory.v1\0").digest()
_SCHEMA = (
    """
    CREATE TABLE vault_state (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        commit_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision >= 0),
        root BLOB NOT NULL CHECK (length(root) = 32),
        seal BLOB NOT NULL CHECK (length(seal) = 32)
    ) STRICT
    """,
    """
    CREATE TABLE entities (
        entity_type TEXT NOT NULL,
        number INTEGER NOT NULL CHECK (number > 0),
        canonical_version INTEGER NOT NULL CHECK (canonical_version > 0),
        record_version INTEGER NOT NULL CHECK (record_version = 1),
        lookup_digest BLOB NOT NULL UNIQUE CHECK (length(lookup_digest) = 32),
        nonce BLOB NOT NULL UNIQUE CHECK (length(nonce) = 12),
        ciphertext BLOB NOT NULL CHECK (length(ciphertext) >= 16),
        revision INTEGER NOT NULL UNIQUE CHECK (revision > 0),
        PRIMARY KEY (entity_type, number)
    ) STRICT
    """,
)
_COLUMNS = "entity_type, number, canonical_version, record_version, lookup_digest, nonce, ciphertext, revision"
_OpaqueID = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
_Slot = Annotated[int, Field(ge=1, le=_MAX_NUMBER)]


class _Maintenance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    kind: Literal["rotate", "wipe"]
    generation_id: _OpaqueID
    key_id: _OpaqueID
    nonce_floor: Annotated[int, Field(ge=0, le=_MAX_LEASE)]


class _Enrollment(BaseModel):
    """The keychain authority. Required fields have no fail-open defaults."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    version: Literal[1]
    vault_id: _OpaqueID
    generation_id: _OpaqueID
    key_id: _OpaqueID
    commit_id: _OpaqueID | None
    pending_commit: _OpaqueID | None
    nonce_floor: Annotated[int, Field(ge=0, le=_MAX_LEASE)]
    token_floors: dict[Entity, _Slot]
    maintenance: _Maintenance | None = None
    retired_generation_id: _OpaqueID | None = None

    @model_validator(mode="after")
    def _validate_transition(self) -> Self:
        if self.commit_id is None and self.pending_commit is None:
            raise ValueError("Missing commit evidence.")
        if self.pending_commit is not None and self.pending_commit == self.commit_id:
            raise ValueError("Invalid transition.")
        if self.maintenance is not None and (
            self.pending_commit is None
            or self.commit_id is None
            or self.maintenance.key_id == self.key_id
            or self.maintenance.generation_id == self.generation_id
        ):
            raise ValueError("Invalid maintenance transition.")
        if self.retired_generation_id == self.generation_id:
            raise ValueError("Retired generation is still active.")
        return self


@dataclass(frozen=True, repr=False)
class _Keys:
    cipher: AESGCM
    lookup: bytes
    encryption_fingerprint: bytes


@dataclass(frozen=True)
class _Commit:
    id: str
    revision: int
    root: bytes


@dataclass(frozen=True, repr=False)
class _Row:
    entity_type: Entity
    number: int
    canonical_version: int
    record_version: int
    lookup: bytes
    nonce: bytes
    ciphertext: bytes
    revision: int


def _frame(*fields: bytes) -> bytes:
    return b"".join(len(part).to_bytes(4, "big") + part for part in fields)


def _number(value: int) -> bytes:
    return value.to_bytes(8, "big")


def _validate_number(value: int) -> None:
    if type(value) is not int or not 1 <= value <= _MAX_NUMBER:
        raise VaultError() from None


def _validate_value(value: bytes) -> None:
    if type(value) is not bytes or not 1 <= len(value) <= _MAX_VALUE_BYTES:
        raise VaultError() from None


def _validate_restore_representation(entity_type: Entity, restore_value: bytes) -> None:
    _validate_value(restore_value)
    try:
        scalar = parse_lossless_json(restore_value)
        render_lossless_json(scalar)
    except PolicyError:
        raise VaultError() from None
    if type(scalar) is not str and (
        type(scalar) is not _Number or entity_type not in _ANALYTICAL or entity_type == "DATE"
    ):
        raise VaultError() from None


def _validate_type(entity_type: Entity) -> None:
    if type(entity_type) is not str or entity_type not in _ENTITIES:
        raise VaultError() from None


def _exists(path: Path) -> bool:
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def _sidecars(path: Path) -> Iterator[Path]:
    for suffix in ("-journal", "-wal", "-shm"):
        yield path.with_name(path.name + suffix)


@contextmanager
def _transaction(path: Path, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    """Open an existing private database and close it after commit or rollback."""
    try:
        _check_private(path)
        for sidecar in _sidecars(path):
            if _exists(sidecar):
                _check_private(sidecar)
        with closing(
            sqlite3.connect(
                path.as_uri() + "?mode=rw", uri=True, timeout=_BUSY_TIMEOUT, isolation_level=None
            )
        ) as connection:
            connection.execute("PRAGMA trusted_schema = OFF")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("PRAGMA temp_store = MEMORY")
            with connection:
                connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield connection
        return
    except (sqlite3.Error, OSError, ValueError):
        pass
    raise VaultError() from None


def _context(enrollment: _Enrollment) -> bytes:
    return _frame(
        _number(_SCHEMA_VERSION),
        enrollment.vault_id.encode("ascii"),
        enrollment.generation_id.encode("ascii"),
        enrollment.key_id.encode("ascii"),
    )


def _seal(keys: _Keys, enrollment: _Enrollment, commit: _Commit) -> bytes:
    # Prove both key entries match, including when the vault has no entity rows yet.
    return digest(
        keys.lookup,
        b"cloakroom.vault.commit.v1\0"
        + _context(enrollment)
        + _frame(
            keys.encryption_fingerprint,
            commit.id.encode("ascii"),
            _number(commit.revision),
            commit.root,
        ),
        "sha256",
    )


def _read_commit(connection: sqlite3.Connection, keys: _Keys, enrollment: _Enrollment) -> _Commit:
    row = connection.execute(
        "SELECT commit_id, revision, root, seal FROM vault_state WHERE singleton = 1"
    ).fetchone()
    if (
        row is None
        or type(row[0]) is not str
        or row[0] != enrollment.commit_id
        or type(row[1]) is not int
        or not 0 <= row[1] <= _MAX_LEASE
        or type(row[2]) is not bytes
        or len(row[2]) != 32
        or type(row[3]) is not bytes
    ):
        raise VaultError() from None
    commit = _Commit(row[0], row[1], row[2])
    if not compare_digest(row[3], _seal(keys, enrollment, commit)):
        raise VaultError() from None
    return commit


def _row_context(row: _Row) -> bytes:
    return _frame(
        row.entity_type.encode("ascii"),
        _number(row.number),
        _number(row.canonical_version),
        _number(row.record_version),
        _number(row.revision),
        row.lookup,
    )


def _extend_root(prev: bytes, row: _Row) -> bytes:
    return sha256(_frame(prev, _row_context(row), row.nonce, row.ciphertext)).digest()


def _parse_row(result: tuple[object, ...]) -> _Row:
    # SQLite data is untrusted until it is authenticated.
    entity_type, number, canonical_version, version, lookup, nonce, ciphertext, revision = result
    if (
        type(entity_type) is not str
        or entity_type not in _ENTITIES
        or type(number) is not int
        or not 1 <= number <= _MAX_NUMBER
        or type(canonical_version) is not int
        or not 1 <= canonical_version <= _MAX_NUMBER
        or type(version) is not int
        or version != _RECORD_VERSION
        or type(lookup) is not bytes
        or len(lookup) != 32
        or type(nonce) is not bytes
        or len(nonce) != 12
        or type(ciphertext) is not bytes
        or not 26 <= len(ciphertext) <= 2 * _MAX_VALUE_BYTES + 24
        or type(revision) is not int
        or not 1 <= revision <= _MAX_LEASE
    ):
        raise VaultError() from None
    return _Row(
        cast(Entity, entity_type),
        number,
        canonical_version,
        version,
        lookup,
        nonce,
        ciphertext,
        revision,
    )


def _check_inventory(
    connection: sqlite3.Connection,
    enrollment: _Enrollment,
    commit: _Commit,
    *,
    deadline: float | None = None,
) -> None:
    root = _EMPTY_ROOT
    revision = 0
    for result in connection.execute(f"SELECT {_COLUMNS} FROM entities ORDER BY revision"):
        if deadline is not None:
            _ensure_deadline(deadline)
        row = _parse_row(result)
        revision += 1
        if (
            row.revision != revision
            or row.number > enrollment.token_floors.get(row.entity_type, 0)
            or not 1 <= int.from_bytes(row.nonce[:8]) <= enrollment.nonce_floor
        ):
            raise VaultError() from None
        root = _extend_root(root, row)
    if revision != commit.revision or not compare_digest(root, commit.root):
        raise VaultError() from None


def _requires_exact_restore(entity_type: Entity, canonical_version: int) -> bool:
    # Version 1 accepted low-level identifiers without typed restore data.
    return entity_type in _ANALYTICAL or (entity_type == "SECRET" and canonical_version >= 2)


def _lookup_digest(
    keys: _Keys,
    enrollment: _Enrollment,
    entity_type: Entity,
    canonical_version: int,
    canonical: bytes,
    restore_value: bytes | None,
) -> bytes:
    _validate_type(entity_type)
    _validate_number(canonical_version)
    _validate_value(canonical)
    identity = b""
    if _requires_exact_restore(entity_type, canonical_version):
        if restore_value is None:
            raise VaultError() from None
        _validate_value(restore_value)
        identity = restore_value
    return digest(
        keys.lookup,
        b"cloakroom.vault.lookup.v1\0"
        + _context(enrollment)
        + _frame(entity_type.encode("ascii"), _number(canonical_version), canonical, identity),
        "sha256",
    )


def _decrypt(keys: _Keys, enrollment: _Enrollment, row: _Row) -> tuple[bytes, bytes]:
    try:
        payload = keys.cipher.decrypt(
            row.nonce,
            row.ciphertext,
            b"cloakroom.vault.row.v1\0" + _context(enrollment) + _row_context(row),
        )
        size = int.from_bytes(payload[:4])
        canonical = payload[4 : 4 + size]
        offset = size + 4
        restore_size = int.from_bytes(payload[offset : offset + 4])
        restore_value = payload[offset + 4 :]
        if len(canonical) == size and len(restore_value) == restore_size:
            _validate_value(restore_value)
            expected = _lookup_digest(
                keys, enrollment, row.entity_type, row.canonical_version, canonical, restore_value
            )
            if compare_digest(expected, row.lookup):
                return canonical, restore_value
    except (InvalidTag, ValueError, OverflowError):
        pass
    raise VaultError() from None


def _read_key(keychain: _Keychain, name: str, deadline: float) -> bytes:
    raw = keychain.get(name, deadline=deadline)
    if raw is not None and len(raw) == 64:
        key = bytes.fromhex(raw)
        if raw == key.hex() and len(key) == 32:
            return key
    raise VaultError() from None


def _load_keys(keychain: _Keychain, enrollment: _Enrollment, deadline: float) -> _Keys:
    aes = _read_key(keychain, enrollment.key_id + ":aes", deadline)
    lookup = _read_key(keychain, enrollment.key_id + ":hmac", deadline)
    if compare_digest(aes, lookup):
        raise VaultError() from None
    return _Keys(AESGCM(aes), lookup, sha256(aes).digest())


def _ensure_deadline(deadline: float) -> None:
    if monotonic() >= deadline:
        raise VaultError() from None


def _verified_commit(path: Path, keys: _Keys, enrollment: _Enrollment, deadline: float) -> _Commit:
    _ensure_deadline(deadline)
    with _transaction(path) as connection:
        commit = _read_commit(connection, keys, enrollment)
        _check_inventory(connection, enrollment, commit, deadline=deadline)
    return commit


def _set_enrollment(keychain: _Keychain, enrollment: _Enrollment, deadline: float) -> None:
    _ensure_deadline(deadline)
    keychain.set(_ENROLLMENT, enrollment.model_dump_json(), deadline=deadline)


def _prepare_keys(keychain: _Keychain, enrollment: _Enrollment, deadline: float) -> _Keys:
    for purpose in ("aes", "hmac"):
        name = enrollment.key_id + ":" + purpose
        if keychain.get(name, deadline=deadline) is None:
            keychain.set(name, token_bytes(32).hex(), deadline=deadline)
    return _load_keys(keychain, enrollment, deadline)


def _write_initial_state(path: Path, enrollment: _Enrollment, keys: _Keys, commit: _Commit) -> None:
    if not _exists(path):
        if any(_exists(file) for file in _sidecars(path)):
            raise VaultError() from None
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    with _transaction(path, write=True) as connection:
        if connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is not None:
            raise VaultError() from None
        for statement in _SCHEMA:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO vault_state VALUES (1, ?, ?, ?, ?)",
            (commit.id, commit.revision, commit.root, _seal(keys, enrollment, commit)),
        )
    _sync_directory(path.parent)


def _observed_commit(path: Path) -> str | None:
    if not _exists(path):
        if any(_exists(file) for file in _sidecars(path)):
            raise VaultError() from None
        return None
    with _transaction(path) as connection:
        if connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is None:
            return None
        result = connection.execute(
            "SELECT commit_id FROM vault_state WHERE singleton = 1"
        ).fetchone()
        if result is not None and type(result[0]) is str:
            commit_id: str = result[0]
            return commit_id
    raise VaultError() from None


def _target_state(source: _Enrollment) -> _Enrollment:
    target = source.pending_commit
    if target is None:
        raise VaultError() from None
    changes: dict[str, object] = {"commit_id": target, "pending_commit": None, "maintenance": None}
    if source.maintenance is not None:
        changes.update(
            generation_id=source.maintenance.generation_id,
            key_id=source.maintenance.key_id,
            nonce_floor=source.maintenance.nonce_floor,
            retired_generation_id=source.generation_id,
        )
    return source.model_copy(update=changes)


def _encrypt_row(
    keys: _Keys,
    enrollment: _Enrollment,
    entity_type: Entity,
    number: int,
    canonical_version: int,
    canonical: bytes,
    restore_value: bytes,
    ordinal: int,
    revision: int,
) -> _Row:
    lookup = _lookup_digest(
        keys, enrollment, entity_type, canonical_version, canonical, restore_value
    )
    nonce = _number(ordinal) + bytes(4)
    row = _Row(
        entity_type, number, canonical_version, _RECORD_VERSION, lookup, nonce, b"", revision
    )
    aad = b"cloakroom.vault.row.v1\0" + _context(enrollment) + _row_context(row)
    return replace(
        row, ciphertext=keys.cipher.encrypt(nonce, _frame(canonical, restore_value), aad)
    )


def _write_row(connection: sqlite3.Connection, row: _Row) -> None:
    changed = connection.execute(
        f"INSERT INTO entities ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            row.entity_type,
            row.number,
            row.canonical_version,
            row.record_version,
            row.lookup,
            row.nonce,
            row.ciphertext,
            row.revision,
        ),
    )
    if changed.rowcount != 1:
        raise VaultError() from None


def _write_commit(
    connection: sqlite3.Connection, keys: _Keys, enrollment: _Enrollment, commit: _Commit
) -> None:
    changed = connection.execute(
        "UPDATE vault_state SET commit_id = ?, revision = ?, root = ?, seal = ? WHERE singleton = 1",
        (commit.id, commit.revision, commit.root, _seal(keys, enrollment, commit)),
    )
    if changed.rowcount != 1:
        raise VaultError() from None


def _replace_generation(
    path: Path,
    source: _Enrollment,
    keys: _Keys,
    target: _Enrollment,
    new_keys: _Keys,
    starting_floors: dict[Entity, int],
    starting_nonce: int,
    deadline: float,
) -> None:
    if target.commit_id is None or source.maintenance is None:
        raise VaultError() from None
    root = _EMPTY_ROOT
    revision = 0
    with _transaction(path, write=True) as connection:
        previous = _read_commit(connection, keys, source)
        _check_inventory(connection, source, previous, deadline=deadline)
        connection.execute("ALTER TABLE entities RENAME TO retired_entities")
        connection.execute(_SCHEMA[1])
        if source.maintenance.kind == "rotate":
            for result in connection.execute(
                f"SELECT {_COLUMNS} FROM retired_entities ORDER BY revision"
            ):
                _ensure_deadline(deadline)
                original = _parse_row(result)
                canonical, value = _decrypt(keys, source, original)
                revision += 1
                entity = original.entity_type
                number = starting_floors.get(entity, 0) + 1
                if (
                    number > target.token_floors.get(entity, 0)
                    or starting_nonce + revision > target.nonce_floor
                ):
                    raise VaultError() from None
                starting_floors[entity] = number
                row = _encrypt_row(
                    new_keys,
                    target,
                    entity,
                    number,
                    original.canonical_version,
                    canonical,
                    value,
                    starting_nonce + revision,
                    revision,
                )
                _write_row(connection, row)
                root = _extend_root(root, row)
        connection.execute("DROP TABLE retired_entities")
        _ensure_deadline(deadline)
        _write_commit(connection, new_keys, target, _Commit(target.commit_id, revision, root))


def _resume_maintenance(
    path: Path, keychain: _Keychain, source: _Enrollment, deadline: float
) -> _Enrollment:
    maintenance = source.maintenance
    if maintenance is None:
        raise VaultError() from None
    keys = _load_keys(keychain, source, deadline)
    with _transaction(path) as connection:
        commit = _read_commit(connection, keys, source)
        _check_inventory(connection, source, commit, deadline=deadline)
        counts = (
            dict(
                connection.execute(
                    "SELECT entity_type, count(*) FROM entities GROUP BY entity_type"
                )
            )
            if maintenance.kind == "rotate"
            else {}
        )
    target = _target_state(source)
    new_keys = (
        _load_keys(keychain, target, deadline)
        if maintenance.nonce_floor
        else _prepare_keys(keychain, target, deadline)
    )
    starting_floors = dict(source.token_floors)
    floors = dict(starting_floors)
    lease = maintenance.nonce_floor
    for entity, count in counts.items():
        number = floors.get(entity, 0) + count
        _validate_number(number)
        floors[entity] = number
        lease += count
    if lease > _MAX_LEASE:
        raise VaultError() from None
    reserved = source.model_copy(
        update={
            "token_floors": floors,
            "maintenance": maintenance.model_copy(update={"nonce_floor": lease}),
        }
    )
    # Both the abandoned numbers and new nonce ordinals stay burned across retries.
    if counts:
        _set_enrollment(keychain, reserved, deadline)
    target = _target_state(reserved)
    _replace_generation(
        path, reserved, keys, target, new_keys, starting_floors, maintenance.nonce_floor, deadline
    )
    return reserved


def _recover(
    path: Path,
    keychain: _Keychain,
    enrollment: _Enrollment,
    deadline: float,
    *,
    initializing: bool = False,
) -> tuple[_Enrollment, _Keys, _Commit]:
    actual = _observed_commit(path)
    target = _target_state(enrollment)
    if actual == enrollment.commit_id:
        if actual is None:
            keys = _prepare_keys(keychain, target, deadline)
            if target.commit_id is None:
                raise VaultError() from None
            _write_initial_state(path, target, keys, _Commit(target.commit_id, 0, _EMPTY_ROOT))
        elif enrollment.maintenance is not None:
            enrollment = _resume_maintenance(path, keychain, enrollment, deadline)
            target = _target_state(enrollment)
        else:
            # Source is current. A failed mint cannot recover its original, so burn its reservations.
            keys = _load_keys(keychain, enrollment, deadline)
            commit = _verified_commit(path, keys, enrollment, deadline)
            active = enrollment.model_copy(update={"pending_commit": None})
            _set_enrollment(keychain, active, deadline)
            return active, keys, commit
    elif actual != target.commit_id or initializing:
        raise VaultError() from None

    keys = _load_keys(keychain, target, deadline)
    commit = _verified_commit(path, keys, target, deadline)
    if enrollment.maintenance is not None:
        # The target is authenticated before retiring either source key. Missing entries are idempotent.
        for purpose in ("aes", "hmac"):
            keychain.delete(enrollment.key_id + ":" + purpose, deadline=deadline)
    _set_enrollment(keychain, target, deadline)
    return target, keys, commit


def _initialize(path: Path, keychain: _Keychain) -> tuple[_Enrollment, _Keys, _Commit]:
    if _exists(path) or any(_exists(file) for file in _sidecars(path)):
        raise VaultError() from None
    init_deadline = monotonic() + _KEYCHAIN_TIMEOUT
    registered = path.with_name("enrollment.registered")
    marker = path.with_name("keychain.pending")
    enrollment = _Enrollment(
        version=1,
        vault_id=uuid4().hex,
        generation_id=uuid4().hex,
        key_id=uuid4().hex,
        commit_id=None,
        pending_commit=uuid4().hex,
        nonce_floor=0,
        token_floors={},
    )
    _create_fence(registered)
    try:
        _set_enrollment(keychain, enrollment, init_deadline)
    except BaseException:
        # Unlink only when pre-mutation failure is positively established, never on post-unlink errors.
        if not keychain.mutation_attempted and not _exists(marker):
            registered.unlink(missing_ok=True)
            _sync_directory(path.parent)
        raise
    return _recover(path, keychain, enrollment, init_deadline, initializing=True)


class VaultStorage:
    """A process-owned vault session with transactional, typed allocation."""

    def __init__(
        self, path: Path, keychain: _Keychain, enrollment: _Enrollment, keys: _Keys, commit: _Commit
    ) -> None:
        self._path = path
        self._keychain = keychain
        self._enrollment = enrollment
        self._keys: _Keys | None = keys
        self._commit = commit
        self._lock = Lock()

    @classmethod
    def initialize(cls) -> AbstractContextManager[Self]:
        """Enroll a verified new profile and open its empty vault."""
        return cls._session("initialize")

    @classmethod
    def open(cls) -> AbstractContextManager[Self]:
        """Open an active vault only when keychain and SQLite evidence agree."""
        return cls._session("open")

    @classmethod
    def recover(cls) -> AbstractContextManager[Self]:
        """Reconcile one recorded transition under exclusive local ownership."""
        return cls._session("recover")

    @classmethod
    def fence_rollback(cls) -> None:
        """Persist a trusted local declaration of a suspected coordinated rollback."""
        try:
            directory = _profile_directory()
            with _take_owner(directory):
                marker = directory / "rollback.fenced"
                if _exists(marker):
                    _check_private(marker)
                else:
                    _create_fence(marker)
            return
        except Exception:
            pass
        raise VaultError() from None

    @classmethod
    @contextmanager
    def _session(cls, mode: Literal["initialize", "open", "recover"]) -> Iterator[Self]:
        try:
            directory = _profile_directory()
            owner = _take_owner(directory)
        except Exception:
            pass
        else:
            marker = directory / "keychain.pending"
            keychain = _Keychain(owner, marker)
            try:
                vault = cls._start(directory / "vault.sqlite3", marker, keychain, mode)
                try:
                    yield vault
                finally:
                    with vault._lock:
                        vault._keys = None
                return
            finally:
                keychain.close()
        raise VaultError() from None

    @classmethod
    def _start(
        cls,
        path: Path,
        marker: Path,
        keychain: _Keychain,
        mode: Literal["initialize", "open", "recover"],
    ) -> Self:
        try:
            if _exists(marker) or _exists(path.with_name("rollback.fenced")):
                raise VaultError() from None
            deadline = monotonic() + _KEYCHAIN_TIMEOUT
            raw = keychain.get(_ENROLLMENT, deadline=deadline)
            if mode == "initialize" and raw is None:
                enrollment, keys, commit = _initialize(path, keychain)
                return cls(path, keychain, enrollment, keys, commit)
            if mode != "initialize" and raw is not None:
                _check_private(path.with_name("enrollment.registered"))
                enrollment = _Enrollment.model_validate_json(canonical_object(raw))
                if enrollment.pending_commit is None:
                    keys = _load_keys(keychain, enrollment, deadline)
                    commit = _verified_commit(path, keys, enrollment, deadline)
                    return cls(path, keychain, enrollment, keys, commit)
                if mode == "recover":
                    enrollment, keys, commit = _recover(
                        path, keychain, enrollment, monotonic() + _MAINTENANCE_TIMEOUT
                    )
                    return cls(path, keychain, enrollment, keys, commit)
        except Exception:
            pass
        raise VaultError() from None

    @contextmanager
    def _operation(self) -> Iterator[_Keys]:
        if not self._lock.acquire(timeout=_BUSY_TIMEOUT):
            raise VaultError() from None
        try:
            keys = self._keys
            if keys is None:
                raise VaultError() from None
            try:
                yield keys
            except Exception:
                self._keys = None
                try:
                    raise VaultError() from None
                except VaultError as failure:
                    # A generator context manager runs with its caller's exception active.
                    failure.__context__ = None
                    raise
        finally:
            self._lock.release()

    @contextmanager
    def _current(self, keys: _Keys, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with _transaction(self._path, write=write) as connection:
            if (
                _read_commit(connection, keys, self._enrollment) != self._commit
                or connection.execute("SELECT count(*) FROM entities").fetchone()[0]
                != self._commit.revision
            ):
                raise VaultError() from None
            yield connection

    def _find(
        self,
        connection: sqlite3.Connection,
        keys: _Keys,
        entity_type: Entity,
        canonical: bytes,
        canonical_version: int,
        restore_value: bytes | None,
    ) -> int | None:
        lookup = _lookup_digest(
            keys, self._enrollment, entity_type, canonical_version, canonical, restore_value
        )
        hit = connection.execute(
            f"SELECT {_COLUMNS} FROM entities WHERE lookup_digest = ?", (lookup,)
        ).fetchone()
        if hit is None:
            return None
        row = _parse_row(hit)
        saved_canonical, saved_value = _decrypt(keys, self._enrollment, row)
        if (
            row.entity_type != entity_type
            or row.canonical_version != canonical_version
            or not compare_digest(saved_canonical, canonical)
            or (
                _requires_exact_restore(entity_type, canonical_version)
                and (restore_value is None or not compare_digest(saved_value, restore_value))
            )
        ):
            raise VaultError() from None
        return row.number

    def lookup_by_canonical(
        self,
        entity_type: Entity,
        canonical: bytes,
        *,
        canonical_version: int = 1,
        restore_value: bytes | None = None,
    ) -> int | None:
        """Authenticate the typed hit before returning its placeholder number."""
        _validate_type(entity_type)
        _validate_number(canonical_version)
        _validate_value(canonical)
        if restore_value is not None:
            _validate_restore_representation(entity_type, restore_value)
        elif _requires_exact_restore(entity_type, canonical_version):
            raise VaultError() from None
        with self._operation() as keys, self._current(keys) as connection:
            return self._find(
                connection, keys, entity_type, canonical, canonical_version, restore_value
            )
        raise VaultError() from None

    def _read_value(
        self, connection: sqlite3.Connection, keys: _Keys, entity_type: Entity, number: int
    ) -> bytes | None:
        hit = connection.execute(
            f"SELECT {_COLUMNS} FROM entities WHERE entity_type = ? AND number = ?",
            (entity_type, number),
        ).fetchone()
        if hit is None:
            return None
        row = _parse_row(hit)
        if row.entity_type != entity_type or row.number != number:
            raise VaultError() from None
        _, value = _decrypt(keys, self._enrollment, row)
        return value

    def decrypt_by_token(self, entity_type: Entity, number: int) -> bytes | None:
        """Return the exact local restore representation for a validated typed token."""
        _validate_type(entity_type)
        _validate_number(number)
        with self._operation() as keys, self._current(keys) as connection:
            return self._read_value(connection, keys, entity_type, number)
        raise VaultError() from None

    @contextmanager
    def _restore_snapshot(
        self, tokens: Collection[tuple[Entity, int]]
    ) -> Iterator[tuple[str, dict[tuple[Entity, int], bytes] | None]]:
        """Keep validation and assembly within the same active generation and SQLite read."""
        with self._operation() as keys, self._current(keys) as connection:
            values: dict[tuple[Entity, int], bytes] = {}
            remaining = _MAX_VALUE_BYTES
            for entity, number in tokens:
                value = self._read_value(connection, keys, entity, number)
                if value is None:
                    yield self._enrollment.generation_id, None
                    return
                remaining -= len(value)
                if remaining < 0:
                    yield self._enrollment.generation_id, None
                    return
                values[entity, number] = value
            yield self._enrollment.generation_id, values

    def is_current_generation(self, generation_id: str) -> bool:
        """Check a locally issued restoration generation before the caller's handoff."""
        try:
            with self._operation() as keys, self._current(keys):
                return self._enrollment.generation_id == generation_id
        except VaultError:
            pass
        return False

    def mint_or_reuse(
        self,
        entity_type: Entity,
        *,
        canonical: bytes,
        restore_value: bytes,
        canonical_version: int = 1,
    ) -> int:
        """Authenticate a reusable mapping or commit the next typed number before returning."""
        _validate_type(entity_type)
        _validate_number(canonical_version)
        _validate_value(canonical)
        _validate_restore_representation(entity_type, restore_value)
        with self._operation() as keys:
            with self._current(keys) as connection:
                existing = self._find(
                    connection, keys, entity_type, canonical, canonical_version, restore_value
                )
            if existing is not None:
                return existing
            number = self._enrollment.token_floors.get(entity_type, 0) + 1
            _validate_number(number)
            self._insert(keys, entity_type, number, canonical_version, canonical, restore_value)
            return number
        raise VaultError() from None

    def store_entity(
        self,
        entity_type: Entity,
        number: int,
        *,
        canonical: bytes,
        restore_value: bytes,
        canonical_version: int = 1,
    ) -> None:
        """Store a trusted explicit number for low-level storage callers."""
        _validate_type(entity_type)
        _validate_number(number)
        _validate_number(canonical_version)
        _validate_value(canonical)
        _validate_restore_representation(entity_type, restore_value)
        with self._operation() as keys:
            with self._current(keys) as connection:
                if (
                    self._find(
                        connection, keys, entity_type, canonical, canonical_version, restore_value
                    )
                    is not None
                ):
                    raise VaultError() from None
            self._insert(keys, entity_type, number, canonical_version, canonical, restore_value)

    def _insert(
        self,
        keys: _Keys,
        entity_type: Entity,
        number: int,
        canonical_version: int,
        canonical: bytes,
        restore_value: bytes,
    ) -> None:
        state = self._enrollment
        if number <= state.token_floors.get(entity_type, 0) or state.nonce_floor >= _MAX_LEASE:
            raise VaultError() from None
        target = uuid4().hex
        ordinal = state.nonce_floor + 1
        intent = state.model_copy(
            update={
                "pending_commit": target,
                "nonce_floor": ordinal,
                "token_floors": {**state.token_floors, entity_type: number},
            }
        )
        deadline = monotonic() + _KEYCHAIN_TIMEOUT
        self._keys = None
        _set_enrollment(self._keychain, intent, deadline)
        revision = self._commit.revision + 1
        active = _target_state(intent)
        with self._current(keys, write=True) as connection:
            # The exclusive vault lock spans reservation and the authenticated transactional recheck.
            if (
                self._find(
                    connection, keys, entity_type, canonical, canonical_version, restore_value
                )
                is not None
            ):
                raise VaultError() from None
            row = _encrypt_row(
                keys,
                state,
                entity_type,
                number,
                canonical_version,
                canonical,
                restore_value,
                ordinal,
                revision,
            )
            commit = _Commit(target, revision, _extend_root(self._commit.root, row))
            _write_row(connection, row)
            _write_commit(connection, keys, state, commit)
            saved = connection.execute(
                f"SELECT {_COLUMNS} FROM entities WHERE entity_type = ? AND number = ?",
                (entity_type, number),
            ).fetchone()
            if (
                saved is None
                or _parse_row(saved) != row
                or _read_commit(connection, keys, active) != commit
            ):
                raise VaultError() from None
        _set_enrollment(self._keychain, active, deadline)
        self._enrollment, self._commit, self._keys = active, commit, keys

    def rotate(self) -> None:
        """Rekey retained values and retire every old placeholder."""
        self._maintain("rotate")

    def wipe(self) -> None:
        """Activate an empty generation and revoke both retired key entries."""
        self._maintain("wipe")

    def _maintain(self, kind: Literal["rotate", "wipe"]) -> None:
        with self._operation() as keys:
            with self._current(keys):
                pass
            deadline = monotonic() + _MAINTENANCE_TIMEOUT
            intent = self._enrollment.model_copy(
                update={
                    "pending_commit": uuid4().hex,
                    "maintenance": _Maintenance(
                        kind=kind, key_id=uuid4().hex, generation_id=uuid4().hex, nonce_floor=0
                    ),
                }
            )
            self._keys = None
            _set_enrollment(self._keychain, intent, deadline)
            self._enrollment, self._keys, self._commit = _recover(
                self._path, self._keychain, intent, deadline
            )
