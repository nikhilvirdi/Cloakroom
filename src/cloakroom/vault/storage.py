"""Local encrypted SQLite storage for one enrolled vault profile."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Collection, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import dataclass, replace
from datetime import timedelta
from hashlib import sha256
from hmac import compare_digest, digest
from pathlib import Path
from secrets import token_bytes
from threading import Lock, RLock
from time import monotonic, time_ns
from typing import Annotated, Literal, Self, cast
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from cloakroom._privacy.encoding import (
    _ANALYTICAL as _ANALYTICAL,
)
from cloakroom._privacy.encoding import (
    _ENTITIES as _ENTITIES,
)
from cloakroom._privacy.encoding import (
    _MAX_ENTRIES,
    _MAX_INVENTORY_BYTES,
)
from cloakroom._privacy.encoding import (
    _MAX_NUMBER as _MAX_NUMBER,
)
from cloakroom._privacy.encoding import (
    _MAX_VALUE_BYTES as _MAX_VALUE_BYTES,
)
from cloakroom._privacy.encoding import (
    _frame as _frame,
)
from cloakroom.canonical import _Number, canonical_object, parse_lossless_json, render_lossless_json
from cloakroom.configuration.models import Entity
from cloakroom.errors import PolicyError, VaultError
from cloakroom.ports.types import (
    Confidentiality,
    HandleMetadata,
    Integrity,
    SinkClass,
    VaultRevision,
)
from cloakroom.vault._envelope import _WRAPPED_SIZE, encrypt_backup, unwrap, wrap
from cloakroom.vault._keychain import _KEYCHAIN_TIMEOUT, _create_fence, _Keychain, _sync_directory
from cloakroom.vault._owner import _check_private, _profile_directory, _take_owner

_SCHEMA_VERSION = 2
_RECORD_VERSION = 1
SCALAR_CANONICAL_VERSION = 3
EXACT_CANONICAL_VERSION = 4
_MAX_LEASE = (1 << 31) - 1
_SQLITE_INT_MAX = (1 << 63) - 1
_BUSY_TIMEOUT = 1.0
# Between complete inventory scans an open session trusts its own last verification while the
# commit is unchanged and no other connection has committed to the database since
# (``PRAGMA data_version``). See docs/DECISIONS.md (cached integrity checks).
_FULL_VERIFY_SECONDS = 300.0
_MAINTENANCE_TIMEOUT = 30.0
_ENROLLMENT = "default:enrollment"
_EMPTY_ROOT = sha256(b"cloakroom.vault.inventory.v1\0").digest()
_EMPTY_ISSUED = sha256(b"cloakroom.vault.issued.v1\0").digest()
_MAX_ISSUED = 50_000
_MAX_PROVENANCE_LENGTH = 256
_SCHEMA = (
    """
    CREATE TABLE vault_state (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        commit_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK (revision >= 0),
        root BLOB NOT NULL CHECK (length(root) = 32),
        seal BLOB NOT NULL CHECK (length(seal) = 32),
        serial INTEGER NOT NULL CHECK (serial >= revision),
        issued_root BLOB NOT NULL CHECK (length(issued_root) = 32),
        wrapped_keys BLOB NOT NULL CHECK (length(wrapped_keys) = 92)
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
        created_at INTEGER NOT NULL CHECK (created_at >= 0),
        PRIMARY KEY (entity_type, number)
    ) STRICT
    """,
    """
    CREATE TABLE issued_handles (
        session_id TEXT NOT NULL,
        entity_type TEXT NOT NULL,
        number INTEGER NOT NULL,
        confidentiality INTEGER NOT NULL CHECK (confidentiality BETWEEN 0 AND 2),
        integrity INTEGER NOT NULL CHECK (integrity BETWEEN 0 AND 2),
        origin_entry_id TEXT NOT NULL,
        allowed_sinks TEXT NOT NULL,
        PRIMARY KEY (session_id, entity_type, number)
    ) STRICT
    """,
)
_COLUMNS = (
    "entity_type, number, canonical_version, record_version, lookup_digest, "
    "nonce, ciphertext, revision, created_at"
)
_ISSUED_COLUMNS = (
    "session_id, entity_type, number, confidentiality, integrity, origin_entry_id, allowed_sinks"
)
_OpaqueID = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]
_Slot = Annotated[int, Field(ge=1, le=_MAX_NUMBER)]


class _Maintenance(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    kind: Literal["rotate", "wipe", "rewrap", "purge"]
    generation_id: _OpaqueID
    key_id: _OpaqueID
    master_id: _OpaqueID
    nonce_floor: Annotated[int, Field(ge=0, le=_MAX_LEASE)]
    cutoff: int | None = None


class _Enrollment(BaseModel):
    """The keychain authority. Required fields have no fail-open defaults."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)

    version: Literal[2]
    vault_id: _OpaqueID
    generation_id: _OpaqueID
    key_id: _OpaqueID
    master_id: _OpaqueID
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
        maintenance = self.maintenance
        if maintenance is not None and (
            self.pending_commit is None
            or self.commit_id is None
            or maintenance.master_id == self.master_id
            or (maintenance.kind == "rewrap") != (maintenance.key_id == self.key_id)
            or (maintenance.kind == "rewrap") != (maintenance.generation_id == self.generation_id)
            or (maintenance.kind == "purge") != (maintenance.cutoff is not None)
        ):
            raise ValueError("Invalid maintenance transition.")
        if self.retired_generation_id == self.generation_id:
            raise ValueError("Retired generation is still active.")
        return self


@dataclass(frozen=True, repr=False)
class _Keys:
    cipher: AESGCM
    lookup: bytes
    material: bytes
    wrapped: bytes


@dataclass(frozen=True)
class _Commit:
    id: str
    revision: int
    root: bytes
    serial: int = 0
    issued_root: bytes = _EMPTY_ISSUED


@dataclass(frozen=True)
class _Verified:
    """The state of the last complete inventory verification of one open session."""

    commit: _Commit
    at: float  # monotonic time of that complete verification
    version: int  # PRAGMA data_version of the monitor connection when it was recorded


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
    created_at: int


@dataclass(frozen=True, slots=True, repr=False)
class _Mapping:
    entity: Entity
    number: int
    version: int
    canonical: bytes
    value: bytes

    def identity(self) -> tuple[Entity, int, bytes, bytes]:
        value = self.value if _requires_exact_restore(self.entity, self.version) else b""
        return self.entity, self.version, self.canonical, value

    def protection(self) -> tuple[Entity, bytes, bytes, int]:
        return self.entity, self.canonical, self.value, self.version


def _number(value: int) -> bytes:
    return value.to_bytes(8, "big")


def _validate_number(value: int) -> None:
    if type(value) is not int or not 1 <= value <= _MAX_NUMBER:
        raise VaultError() from None


def _validate_value(value: bytes) -> None:
    if type(value) is not bytes or not 1 <= len(value) <= _MAX_VALUE_BYTES:
        raise VaultError() from None


def _validate_restore_representation(
    entity_type: Entity, restore_value: bytes, canonical_version: int
) -> None:
    _validate_value(restore_value)
    try:
        scalar = parse_lossless_json(restore_value)
        render_lossless_json(scalar)
    except PolicyError:
        raise VaultError() from None
    if type(scalar) is not str and not (
        entity_type != "DATE"
        and (
            (type(scalar) is _Number and entity_type in _ANALYTICAL)
            or (
                canonical_version in (SCALAR_CANONICAL_VERSION, EXACT_CANONICAL_VERSION)
                and entity_type not in _ANALYTICAL
                and type(scalar) in (_Number, bool)
            )
        )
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
def _connection(path: Path) -> Iterator[sqlite3.Connection]:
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
            yield connection
        return
    except (sqlite3.Error, OSError, ValueError):
        pass
    raise VaultError() from None


@contextmanager
def _transaction(path: Path, *, write: bool = False) -> Iterator[sqlite3.Connection]:
    with _connection(path) as connection, connection:
        connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield connection


def _compact(path: Path) -> None:
    with _connection(path) as connection:
        connection.execute("VACUUM")
        if connection.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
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
            sha256(keys.material[:32]).digest(),
            commit.id.encode("ascii"),
            _number(commit.revision),
            commit.root,
            _number(commit.serial),
            commit.issued_root,
        ),
        "sha256",
    )


def _read_commit(connection: sqlite3.Connection, keys: _Keys, enrollment: _Enrollment) -> _Commit:
    row = connection.execute(
        "SELECT commit_id, revision, root, seal, serial, issued_root, wrapped_keys "
        "FROM vault_state WHERE singleton = 1"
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
        or type(row[4]) is not int
        or not row[1] <= row[4] <= _SQLITE_INT_MAX
        or type(row[5]) is not bytes
        or len(row[5]) != 32
        or type(row[6]) is not bytes
        or not compare_digest(row[6], keys.wrapped)
    ):
        raise VaultError() from None
    commit = _Commit(row[0], row[1], row[2], row[4], row[5])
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
        _number(row.created_at),
        row.lookup,
    )


def _extend_root(prev: bytes, row: _Row) -> bytes:
    return sha256(_frame(prev, _row_context(row), row.nonce, row.ciphertext)).digest()


def _parse_row(result: tuple[object, ...]) -> _Row:
    # SQLite data is untrusted until it is authenticated.
    (
        entity_type,
        number,
        canonical_version,
        version,
        lookup,
        nonce,
        ciphertext,
        revision,
        created_at,
    ) = result
    if (
        type(entity_type) is not str
        or entity_type not in _ENTITIES
        or type(number) is not int
        or not 1 <= number <= _MAX_NUMBER
        or type(canonical_version) is not int
        or not 1 <= canonical_version <= _SQLITE_INT_MAX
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
        or type(created_at) is not int
        or not 0 <= created_at <= _SQLITE_INT_MAX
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
        created_at,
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
    if (
        revision != commit.revision
        or not compare_digest(root, commit.root)
        or not compare_digest(_issued_root(connection, deadline), commit.issued_root)
    ):
        raise VaultError() from None


def _issued_root(connection: sqlite3.Connection, deadline: float | None = None) -> bytes:
    root = _EMPTY_ISSUED
    for count, row in enumerate(
        connection.execute(
            f"SELECT {_ISSUED_COLUMNS} FROM issued_handles ORDER BY session_id, entity_type, number"
        ),
        start=1,
    ):
        if deadline is not None:
            _ensure_deadline(deadline)
        if count > _MAX_ISSUED:
            raise VaultError() from None
        root = sha256(_frame(root, render_lossless_json(list(row)))).digest()
    return root


def _requires_exact_restore(entity_type: Entity, canonical_version: int) -> bool:
    # Version 1 accepted low-level identifiers without typed restore data.
    return (
        entity_type in _ANALYTICAL
        or canonical_version == EXACT_CANONICAL_VERSION
        or (entity_type == "SECRET" and canonical_version >= 2)
    )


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


def _wrap_context(enrollment: _Enrollment) -> bytes:
    return (
        b"cloakroom.vault.envelope.v2\0"
        + _context(enrollment)
        + enrollment.master_id.encode("ascii")
    )


def _key_material(material: bytes, wrapped: bytes) -> _Keys:
    if len(material) != 64 or compare_digest(material[:32], material[32:]):
        raise VaultError() from None
    return _Keys(AESGCM(material[:32]), material[32:], material, wrapped)


def _load_keys(path: Path, keychain: _Keychain, enrollment: _Enrollment, deadline: float) -> _Keys:
    master = _read_key(keychain, enrollment.master_id + ":master", deadline)
    with _transaction(path) as connection:
        row = connection.execute(
            "SELECT wrapped_keys FROM vault_state WHERE singleton = 1"
        ).fetchone()
        if row is None or type(row[0]) is not bytes or len(row[0]) != _WRAPPED_SIZE:
            raise VaultError() from None
        wrapped = row[0]
    return _key_material(unwrap(master, wrapped, _wrap_context(enrollment)), wrapped)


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


def _prepare_keys(
    keychain: _Keychain,
    enrollment: _Enrollment,
    deadline: float,
    *,
    previous_material: bytes | None = None,
    provision: bool = True,
) -> _Keys:
    name = enrollment.master_id + ":master"
    if provision and keychain.get(name, deadline=deadline) is None:
        keychain.set(name, token_bytes(32).hex(), deadline=deadline)
    master = _read_key(keychain, name, deadline)
    material = token_bytes(64) if previous_material is None else previous_material
    return _key_material(material, wrap(master, material, _wrap_context(enrollment)))


class _AllocationRefused(VaultError):
    """Ordinary capacity refusal before a durable transition begins."""


class _RotationCapacity(VaultError):
    """A verified source has insufficient capacity for a fresh target generation."""


def _rotation_counts(
    connection: sqlite3.Connection, source: _Enrollment, previous_lease: int = 0
) -> dict[Entity, int]:
    counts: dict[Entity, int] = dict(
        connection.execute("SELECT entity_type, count(*) FROM entities GROUP BY entity_type")
    )
    if any(
        source.token_floors.get(entity, 0) + count > _MAX_NUMBER for entity, count in counts.items()
    ):
        raise _RotationCapacity() from None
    if previous_lease + sum(counts.values()) > _MAX_LEASE:
        if previous_lease:
            raise VaultError() from None
        raise _RotationCapacity() from None
    return counts


def _write_initial_state(path: Path, enrollment: _Enrollment, keys: _Keys, commit: _Commit) -> None:
    if not _exists(path):
        if any(_exists(file) for file in _sidecars(path)):
            raise VaultError() from None
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    with _connection(path) as connection:
        if connection.execute("PRAGMA journal_mode = WAL").fetchone() != ("wal",):
            raise VaultError() from None
    with _transaction(path, write=True) as connection:
        if connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is not None:
            raise VaultError() from None
        for statement in _SCHEMA:
            connection.execute(statement)
        connection.execute(
            "INSERT INTO vault_state VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
            (
                commit.id,
                commit.revision,
                commit.root,
                _seal(keys, enrollment, commit),
                commit.serial,
                commit.issued_root,
                keys.wrapped,
            ),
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
            master_id=source.maintenance.master_id,
            nonce_floor=source.maintenance.nonce_floor,
            retired_generation_id=(
                source.retired_generation_id
                if source.maintenance.kind == "rewrap"
                else source.generation_id
            ),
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
    *,
    created_at: int | None = None,
) -> _Row:
    lookup = _lookup_digest(
        keys, enrollment, entity_type, canonical_version, canonical, restore_value
    )
    nonce = _number(ordinal) + bytes(4)
    row = _Row(
        entity_type,
        number,
        canonical_version,
        _RECORD_VERSION,
        lookup,
        nonce,
        b"",
        revision,
        time_ns() // 1000 if created_at is None else created_at,
    )
    aad = b"cloakroom.vault.row.v1\0" + _context(enrollment) + _row_context(row)
    return replace(
        row, ciphertext=keys.cipher.encrypt(nonce, _frame(canonical, restore_value), aad)
    )


def _write_row(connection: sqlite3.Connection, row: _Row) -> None:
    changed = connection.execute(
        f"INSERT INTO entities ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            row.entity_type,
            row.number,
            row.canonical_version,
            row.record_version,
            row.lookup,
            row.nonce,
            row.ciphertext,
            row.revision,
            row.created_at,
        ),
    )
    if changed.rowcount != 1:
        raise VaultError() from None


def _write_commit(
    connection: sqlite3.Connection, keys: _Keys, enrollment: _Enrollment, commit: _Commit
) -> None:
    changed = connection.execute(
        "UPDATE vault_state SET commit_id = ?, revision = ?, root = ?, seal = ?, serial = ?, "
        "issued_root = ?, wrapped_keys = ? WHERE singleton = 1",
        (
            commit.id,
            commit.revision,
            commit.root,
            _seal(keys, enrollment, commit),
            commit.serial,
            commit.issued_root,
            keys.wrapped,
        ),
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
        connection.execute("PRAGMA secure_delete = ON")
        previous = _read_commit(connection, keys, source)
        _check_inventory(connection, source, previous, deadline=deadline)
        connection.execute("ALTER TABLE entities RENAME TO retired_entities")
        connection.execute(_SCHEMA[1])
        if source.maintenance.kind in ("rotate", "purge"):
            for result in connection.execute(
                f"SELECT {_COLUMNS} FROM retired_entities ORDER BY revision"
            ):
                _ensure_deadline(deadline)
                original = _parse_row(result)
                cutoff = source.maintenance.cutoff
                if cutoff is not None and original.created_at < cutoff:
                    continue
                canonical, value = _decrypt(keys, source, original)
                revision += 1
                entity = original.entity_type
                number = (
                    original.number if cutoff is not None else starting_floors.get(entity, 0) + 1
                )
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
                    created_at=original.created_at,
                )
                _write_row(connection, row)
                root = _extend_root(root, row)
        if source.maintenance.kind == "purge":
            connection.execute(
                "DELETE FROM issued_handles WHERE NOT EXISTS (SELECT 1 FROM entities e "
                "WHERE e.entity_type = issued_handles.entity_type AND e.number = issued_handles.number)"
            )
        else:
            connection.execute("DELETE FROM issued_handles")
        connection.execute("DROP TABLE retired_entities")
        issued = _issued_root(connection, deadline)
        _ensure_deadline(deadline)
        commit = _Commit(target.commit_id, revision, root, revision, issued)
        _write_commit(connection, new_keys, target, commit)


def _resume_maintenance(
    path: Path, keychain: _Keychain, source: _Enrollment, deadline: float
) -> _Enrollment:
    maintenance = source.maintenance
    if maintenance is None:
        raise VaultError() from None
    keys = _load_keys(path, keychain, source, deadline)
    with _transaction(path) as connection:
        commit = _read_commit(connection, keys, source)
        _check_inventory(connection, source, commit, deadline=deadline)
        counts = (
            _rotation_counts(connection, source, maintenance.nonce_floor)
            if maintenance.kind == "rotate"
            else {}
        )
        retained = (
            connection.execute(
                "SELECT COUNT(*) FROM entities WHERE created_at >= ?", (maintenance.cutoff,)
            ).fetchone()[0]
            if maintenance.kind == "purge"
            else 0
        )
    target = _target_state(source)
    if maintenance.kind == "rewrap":
        new_keys = _prepare_keys(keychain, target, deadline, previous_material=keys.material)
        if target.commit_id is None:
            raise VaultError() from None
        with _transaction(path, write=True) as connection:
            if _read_commit(connection, keys, source) != commit:
                raise VaultError() from None
            _check_inventory(connection, source, commit, deadline=deadline)
            upgraded = replace(commit, id=target.commit_id, serial=commit.serial + 1)
            _write_commit(connection, new_keys, target, upgraded)
        return source
    new_keys = _prepare_keys(keychain, target, deadline, provision=not maintenance.nonce_floor)
    starting_floors = dict(source.token_floors)
    floors = dict(starting_floors)
    lease = maintenance.nonce_floor + retained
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
    if counts or retained:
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
            try:
                enrollment = _resume_maintenance(path, keychain, enrollment, deadline)
            except _RotationCapacity:
                # Source is authenticated and there is no target commit to activate.
                keys = _load_keys(path, keychain, enrollment, deadline)
                commit = _verified_commit(path, keys, enrollment, deadline)
                keychain.delete(target.master_id + ":master", deadline=deadline)
                active = enrollment.model_copy(update={"pending_commit": None, "maintenance": None})
                _set_enrollment(keychain, active, deadline)
                return active, keys, commit
            target = _target_state(enrollment)
        else:
            # Source is current. A failed mint cannot recover its original, so burn its reservations.
            keys = _load_keys(path, keychain, enrollment, deadline)
            commit = _verified_commit(path, keys, enrollment, deadline)
            active = enrollment.model_copy(update={"pending_commit": None})
            _set_enrollment(keychain, active, deadline)
            return active, keys, commit
    elif actual != target.commit_id or initializing:
        raise VaultError() from None

    keys = _load_keys(path, keychain, target, deadline)
    commit = _verified_commit(path, keys, target, deadline)
    if enrollment.maintenance is not None:
        # Authenticate the target before erasing access to the retired envelope.
        keychain.delete(enrollment.master_id + ":master", deadline=deadline)
        if enrollment.maintenance.kind == "purge":
            _compact(path)
    _set_enrollment(keychain, target, deadline)
    return target, keys, commit


def _initialize(path: Path, keychain: _Keychain) -> tuple[_Enrollment, _Keys, _Commit]:
    if _exists(path) or any(_exists(file) for file in _sidecars(path)):
        raise VaultError() from None
    init_deadline = monotonic() + _KEYCHAIN_TIMEOUT
    registered = path.with_name("enrollment.registered")
    marker = path.with_name("keychain.pending")
    key_id = uuid4().hex
    enrollment = _Enrollment(
        version=2,
        vault_id=uuid4().hex,
        generation_id=uuid4().hex,
        key_id=key_id,
        master_id=key_id,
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
        self._verified: _Verified | None = None
        self._monitor: sqlite3.Connection | None = None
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
                vault = cls._start(directory / "vault.db", marker, keychain, mode)
                try:
                    yield vault
                finally:
                    with vault._lock:
                        vault._keys = None
                        vault._close_monitor()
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
                    keys = _load_keys(path, keychain, enrollment, deadline)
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
            except _AllocationRefused:
                raise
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

    def _data_version(self) -> int:
        """SQLite's counter of commits made by any connection other than the monitor itself."""
        try:
            if self._monitor is None:
                self._monitor = sqlite3.connect(
                    self._path.as_uri() + "?mode=rw",
                    uri=True,
                    timeout=_BUSY_TIMEOUT,
                    isolation_level=None,
                    check_same_thread=False,  # every use is under the session lock
                )
                self._monitor.execute("PRAGMA trusted_schema = OFF")
            return int(self._monitor.execute("PRAGMA data_version").fetchone()[0])
        except (sqlite3.Error, OSError, ValueError):
            raise VaultError() from None

    def _close_monitor(self) -> None:
        monitor, self._monitor = self._monitor, None
        self._verified = None
        if monitor is not None:
            monitor.close()

    @contextmanager
    def _current(self, keys: _Keys, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        # Read before the transaction: a commit that lands after this read is seen as a change.
        version = self._data_version()
        with _transaction(self._path, write=write) as connection:
            if _read_commit(connection, keys, self._enrollment) != self._commit:
                raise VaultError() from None
            known = self._verified
            if not (
                known is not None
                and known.commit == self._commit
                and known.version == version
                and monotonic() - known.at < _FULL_VERIFY_SECONDS
            ):
                self._verified = None
                _check_inventory(
                    connection,
                    self._enrollment,
                    self._commit,
                    deadline=monotonic() + _KEYCHAIN_TIMEOUT,
                )
                self._verified = _Verified(self._commit, monotonic(), version)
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
            _validate_restore_representation(entity_type, restore_value, canonical_version)
        elif _requires_exact_restore(entity_type, canonical_version):
            raise VaultError() from None
        with self._operation() as keys, self._current(keys) as connection:
            return self._find(
                connection, keys, entity_type, canonical, canonical_version, restore_value
            )
        raise VaultError() from None

    def _read_value(
        self,
        connection: sqlite3.Connection,
        keys: _Keys,
        entity_type: Entity,
        number: int,
        *,
        scoped: bool,
    ) -> tuple[bytes, int] | None:
        hit = connection.execute(
            f"SELECT {_COLUMNS} FROM entities WHERE entity_type = ? AND number = ?",
            (entity_type, number),
        ).fetchone()
        if hit is None:
            return None
        row = _parse_row(hit)
        if row.entity_type != entity_type or row.number != number:
            raise VaultError() from None
        if not scoped and row.canonical_version == EXACT_CANONICAL_VERSION:
            return None
        _, value = _decrypt(keys, self._enrollment, row)
        return value, row.canonical_version

    def _issued_metadata(
        self, connection: sqlite3.Connection, session_id: str, entity: Entity, number: int
    ) -> HandleMetadata | None:
        row = connection.execute(
            "SELECT confidentiality, integrity, origin_entry_id, allowed_sinks "
            "FROM issued_handles WHERE session_id = ? AND entity_type = ? AND number = ?",
            (session_id, entity, number),
        ).fetchone()
        if row is None:
            return None
        return HandleMetadata(
            f"[{entity}_{number}]",
            session_id,
            entity,
            Confidentiality(row[0]),
            Integrity(row[1]),
            row[2],
            frozenset(SinkClass(sink) for sink in json.loads(row[3])),
        )

    def _session_metadata(
        self, session_id: str, tokens: Collection[tuple[Entity, int]]
    ) -> tuple[HandleMetadata | None, ...]:
        with self._operation() as keys, self._current(keys) as connection:
            return tuple(self._issued_metadata(connection, session_id, *token) for token in tokens)

    @contextmanager
    def _restore_snapshot(
        self,
        tokens: Collection[tuple[Entity, int]],
        *,
        session_id: str | None = None,
        expected: VaultRevision | None = None,
    ) -> Iterator[tuple[VaultRevision, dict[tuple[Entity, int], tuple[bytes, int]] | None]]:
        """Read one authenticated snapshot. Check all scoped memberships before reading values."""
        with self._operation() as keys, self._current(keys) as connection:
            state = self._enrollment.generation_id, self._commit.serial
            if expected is not None and state != expected:
                yield state, None
                return
            if session_id is not None:
                metadata = tuple(self._issued_metadata(connection, session_id, *t) for t in tokens)
                if None in metadata:
                    yield state, None
                    return
            values: dict[tuple[Entity, int], tuple[bytes, int]] = {}
            remaining = _MAX_VALUE_BYTES
            for entity, number in tokens:
                value = self._read_value(
                    connection, keys, entity, number, scoped=session_id is not None
                )
                if value is None:
                    yield state, None
                    return
                remaining -= len(value[0])
                if remaining < 0:
                    yield state, None
                    return
                values[entity, number] = value
            yield state, values

    def is_current_generation(self, generation_id: str) -> bool:
        """Check a locally issued restoration generation before the caller's handoff."""
        try:
            with self._operation() as keys, self._current(keys):
                return self._enrollment.generation_id == generation_id
        except VaultError:
            pass
        return False

    def current_revision(self) -> tuple[str, int]:
        """Return the authenticated active generation ID and committed vault revision."""
        with self._operation() as keys, self._current(keys):
            return self._enrollment.generation_id, self._commit.serial
        raise VaultError() from None

    def list_entries(self) -> tuple[tuple[Entity, int], ...]:
        """Return active typed token identifiers in the current generation without plaintexts."""
        with self._operation() as keys, self._current(keys) as connection:
            rows = connection.execute(
                "SELECT entity_type, number FROM entities ORDER BY entity_type, number"
            ).fetchall()
            result: list[tuple[Entity, int]] = []
            for entity_type, number in rows:
                _validate_type(entity_type)
                _validate_number(number)
                result.append((entity_type, number))
            return tuple(result)
        raise VaultError() from None

    def active_snapshot(
        self, *, max_entries: int = _MAX_ENTRIES, max_bytes: int = _MAX_INVENTORY_BYTES
    ) -> tuple[str, int, tuple[tuple[Entity, bytes, bytes, int], ...]]:
        """Return bounded, authenticated comparison and restore material."""
        state, serial, entries = self._snapshot_mappings(max_entries, max_bytes)
        return state.generation_id, serial, tuple(row.protection() for row in entries)

    def preview_mints(self, *, max_entries: int, max_bytes: int) -> _AllocationPlan:
        if (
            type(max_entries) is not int
            or type(max_bytes) is not int
            or min(max_entries, max_bytes) < 1
        ):
            raise VaultError() from None
        max_entries = min(max_entries, _MAX_ENTRIES)
        max_bytes = min(max_bytes, _MAX_INVENTORY_BYTES)
        state, serial, entries = self._snapshot_mappings(max_entries, max_bytes)
        return _AllocationPlan(self, state, serial, entries, max_entries, max_bytes)

    def _snapshot_mappings(
        self, max_entries: int, max_bytes: int
    ) -> tuple[_Enrollment, int, tuple[_Mapping, ...]]:
        with self._operation() as keys:
            if self._commit.revision <= min(max_entries, _MAX_ENTRIES):
                with _transaction(self._path) as connection:
                    if _read_commit(connection, keys, self._enrollment) != self._commit:
                        raise VaultError() from None
                    entries: list[_Mapping] = []
                    remaining = min(max_bytes, _MAX_INVENTORY_BYTES)
                    root = _EMPTY_ROOT
                    deadline = monotonic() + _KEYCHAIN_TIMEOUT
                    for hit in connection.execute(
                        f"SELECT {_COLUMNS} FROM entities ORDER BY revision"
                    ):
                        _ensure_deadline(deadline)
                        row = _parse_row(hit)
                        if (
                            row.revision != len(entries) + 1
                            or row.number > self._enrollment.token_floors.get(row.entity_type, 0)
                            or not 1
                            <= int.from_bytes(row.nonce[:8])
                            <= self._enrollment.nonce_floor
                        ):
                            raise VaultError() from None
                        remaining -= len(row.ciphertext) - 24  # AEAD tag and two frame lengths.
                        if remaining < 0:
                            break
                        root = _extend_root(root, row)
                        canonical, restore_value = _decrypt(keys, self._enrollment, row)
                        entries.append(
                            _Mapping(
                                row.entity_type,
                                row.number,
                                row.canonical_version,
                                canonical,
                                restore_value,
                            )
                        )
                    else:
                        if (
                            len(entries) != self._commit.revision
                            or not compare_digest(root, self._commit.root)
                            or not compare_digest(
                                _issued_root(connection, deadline), self._commit.issued_root
                            )
                        ):
                            raise VaultError() from None
                        return self._enrollment, self._commit.serial, tuple(entries)
        raise VaultError() from None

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
        _validate_restore_representation(entity_type, restore_value, canonical_version)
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

    def _mint_from_authenticated_date(
        self,
        *,
        source: bytes,
        target: bytes,
        version: int,
        restore_value: bytes,
        generation_id: str,
    ) -> int:
        _validate_value(source)
        _validate_value(target)
        _validate_restore_representation("DATE", restore_value, version)
        with self._operation() as keys:
            if self._enrollment.generation_id == generation_id:
                with self._current(keys) as connection:
                    if not any(
                        self._find(connection, keys, "DATE", source, v, restore_value) is not None
                        for v in (2, EXACT_CANONICAL_VERSION)
                    ):
                        raise VaultError() from None
                    hit = self._find(connection, keys, "DATE", target, version, restore_value)
                if hit is not None:
                    return hit
                number = self._enrollment.token_floors.get("DATE", 0) + 1
                _validate_number(number)
                self._insert(keys, "DATE", number, version, target, restore_value)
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
        _validate_restore_representation(entity_type, restore_value, canonical_version)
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
        self._insert_batch(
            keys, (_Mapping(entity_type, number, canonical_version, canonical, restore_value),)
        )

    def _materialize(
        self,
        source: _Enrollment,
        pending: tuple[_Mapping, ...],
        issued: tuple[tuple[Entity, int, HandleMetadata], ...],
    ) -> VaultRevision:
        with self._operation() as keys:
            # This identity pins the authenticated commit and burned allocation floors.
            if self._enrollment is source:
                self._insert_batch(keys, pending, issued)
                return self._enrollment.generation_id, self._commit.serial
        raise VaultError() from None

    def _insert_batch(
        self,
        keys: _Keys,
        pending: tuple[_Mapping, ...],
        issued: tuple[tuple[Entity, int, HandleMetadata], ...] = (),
    ) -> None:
        state = self._enrollment
        writes: list[tuple[str, Entity, int, int, int, str, str]] = []
        with self._current(keys) as connection:
            size = connection.execute(
                "SELECT COALESCE(SUM(length(ciphertext) - 24), 0) FROM entities"
            ).fetchone()[0]
            if (
                self._commit.revision + len(pending) > _MAX_ENTRIES
                or size + sum(len(item.canonical) + len(item.value) for item in pending)
                > _MAX_INVENTORY_BYTES
            ):
                raise _AllocationRefused() from None
            new_issues = 0
            for entity, number, meta in issued:
                old = self._issued_metadata(connection, meta.session_id, entity, number)
                current = meta
                if old is None:
                    new_issues += 1
                else:
                    current = replace(
                        old,
                        confidentiality=max(old.confidentiality, meta.confidentiality),
                        integrity=min(old.integrity, meta.integrity),
                        allowed_sinks=old.allowed_sinks & meta.allowed_sinks,
                    )
                    if current == old:
                        continue
                    current = replace(current, origin_entry_id=meta.origin_entry_id)
                writes.append(
                    (
                        current.session_id,
                        entity,
                        number,
                        current.confidentiality,
                        current.integrity,
                        current.origin_entry_id,
                        json.dumps(sorted(current.allowed_sinks), separators=(",", ":")),
                    )
                )
            if (
                new_issues
                and connection.execute("SELECT COUNT(*) FROM issued_handles").fetchone()[0]
                + new_issues
                > _MAX_ISSUED
            ):
                raise _AllocationRefused() from None
        if not pending and not writes:
            return
        floors = dict(state.token_floors)
        if state.nonce_floor + len(pending) > _MAX_LEASE:
            raise _AllocationRefused() from None
        for item in pending:
            if item.number <= floors.get(item.entity, 0):
                raise VaultError() from None
            floors[item.entity] = item.number
        target = uuid4().hex
        intent = state.model_copy(
            update={
                "pending_commit": target,
                "nonce_floor": state.nonce_floor + len(pending),
                "token_floors": floors,
            }
        )
        deadline = monotonic() + _KEYCHAIN_TIMEOUT
        self._keys = None
        _set_enrollment(self._keychain, intent, deadline)
        active = _target_state(intent)
        root = self._commit.root
        with self._current(keys, write=True) as connection:
            for offset, item in enumerate(pending, start=1):
                _ensure_deadline(deadline)
                if (
                    self._find(
                        connection, keys, item.entity, item.canonical, item.version, item.value
                    )
                    is not None
                ):
                    raise VaultError() from None
                row = _encrypt_row(
                    keys,
                    state,
                    item.entity,
                    item.number,
                    item.version,
                    item.canonical,
                    item.value,
                    state.nonce_floor + offset,
                    self._commit.revision + offset,
                )
                _write_row(connection, row)
                saved = connection.execute(
                    f"SELECT {_COLUMNS} FROM entities WHERE entity_type = ? AND number = ?",
                    (item.entity, item.number),
                ).fetchone()
                if saved is None or _parse_row(saved) != row:
                    raise VaultError() from None
                root = _extend_root(root, row)
            connection.executemany(
                f"INSERT INTO issued_handles ({_ISSUED_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(session_id, entity_type, number) DO UPDATE SET "
                "confidentiality=excluded.confidentiality, integrity=excluded.integrity, "
                "origin_entry_id=excluded.origin_entry_id, allowed_sinks=excluded.allowed_sinks",
                writes,
            )
            commit = _Commit(
                target,
                self._commit.revision + len(pending),
                root,
                self._commit.serial + max(1, len(pending)),
                _issued_root(connection, deadline),
            )
            _write_commit(connection, keys, state, commit)
            if _read_commit(connection, keys, active) != commit:
                raise VaultError() from None
            # The state before this write was verified above and the new root was extended and
            # recomputed from it, so this write leaves the session verified at the same age.
            verified_at = self._verified.at if self._verified is not None else monotonic()
        _set_enrollment(self._keychain, active, deadline)
        self._enrollment, self._commit, self._keys = active, commit, keys
        self._verified = _Verified(commit, verified_at, self._data_version())

    def rotate(self) -> None:
        """Rekey retained values and retire every old placeholder."""
        if self._maintain("rotate") is None:
            raise VaultError() from None

    def rotate_keys(self) -> None:
        """Rewrap the same data keys under a fresh OS keychain master key."""
        self._maintain("rewrap")

    def export_backup(self, passphrase: str) -> bytes:
        """Export an authenticated, passphrase-encrypted recovery image."""
        with self._operation() as keys, self._current(keys) as connection:
            with closing(sqlite3.connect(":memory:")) as backup:
                connection.backup(backup)
                image = backup.serialize()
            # The online backup is self-contained. Export it with a non-WAL file header.
            image = image[:18] + b"\x01\x01" + image[20:]
            payload = _frame(
                self._enrollment.model_dump_json().encode("utf-8"), keys.material, image
            )
        return encrypt_backup(payload, passphrase)

    def purge_older_than(self, duration: timedelta) -> int:
        """Erase expired mappings by retiring the old data keys and compacting storage."""
        if type(duration) is not timedelta or duration <= timedelta(0):
            raise VaultError() from None
        age = (duration.days * 86_400 + duration.seconds) * 1_000_000 + duration.microseconds
        result = self._maintain("purge", cutoff=max(0, time_ns() // 1000 - age))
        if result is None:
            raise VaultError() from None
        return result

    def wipe(self) -> None:
        """Activate an empty generation and revoke the retired master key."""
        self._maintain("wipe")

    def _maintain(
        self,
        kind: Literal["rotate", "wipe", "rewrap", "purge"],
        *,
        cutoff: int | None = None,
    ) -> int | None:
        with self._operation() as keys:
            with self._current(keys) as connection:
                try:
                    if kind == "rotate":
                        _rotation_counts(connection, self._enrollment)
                except _RotationCapacity:
                    return None
                expired = 0
                if cutoff is not None:
                    expired = connection.execute(
                        "SELECT COUNT(*) FROM entities WHERE created_at < ?", (cutoff,)
                    ).fetchone()[0]
                    if not expired:
                        return 0
            deadline = monotonic() + _MAINTENANCE_TIMEOUT
            state = self._enrollment
            master = uuid4().hex
            intent = state.model_copy(
                update={
                    "pending_commit": uuid4().hex,
                    "maintenance": _Maintenance(
                        kind=kind,
                        key_id=state.key_id if kind == "rewrap" else master,
                        generation_id=state.generation_id if kind == "rewrap" else uuid4().hex,
                        master_id=master,
                        nonce_floor=state.nonce_floor if kind == "rewrap" else 0,
                        cutoff=cutoff,
                    ),
                }
            )
            self._keys = None
            _set_enrollment(self._keychain, intent, deadline)
            self._enrollment, self._keys, self._commit = _recover(
                self._path, self._keychain, intent, deadline
            )
            return expired
        raise VaultError() from None


class _AllocationPlan:
    """Request-local mappings over one authenticated inventory and its allocation floors."""

    def __init__(
        self,
        storage: VaultStorage,
        source: _Enrollment,
        serial: int,
        entries: tuple[_Mapping, ...],
        max_entries: int,
        max_bytes: int,
    ) -> None:
        self._storage = storage
        self._source = source
        self._serial = serial
        self._entries = entries
        self._lock = RLock()
        self._used: set[tuple[Entity, int]] = set()
        self._numbers = {entry.identity(): entry.number for entry in entries}
        self._floors = dict(source.token_floors)
        self._pending: list[_Mapping] = []
        self._bytes = sum(len(row.canonical) + len(row.value) for row in entries)
        self._max_entries = max_entries
        self._max_bytes = max_bytes
        self._sealed = False

    @property
    def source_state(self) -> tuple[str, int]:
        return self._source.generation_id, self._serial

    def current_revision(self) -> tuple[str, int]:
        with self._lock:
            return self._source.generation_id, self._serial + len(self._pending)

    def active_snapshot(
        self, *, max_entries: int, max_bytes: int
    ) -> tuple[str, int, tuple[tuple[Entity, bytes, bytes, int], ...]]:
        with self._lock:
            generation, count = self.current_revision()
            if len(self._numbers) > max_entries or self._bytes > max_bytes:
                raise VaultError() from None
            return (
                generation,
                count,
                tuple(row.protection() for row in (*self._entries, *self._pending)),
            )

    def mint_or_reuse(
        self, entity_type: Entity, *, canonical: bytes, restore_value: bytes, canonical_version: int
    ) -> int:
        with self._lock:
            return self._predict(entity_type, canonical, restore_value, canonical_version)

    def _predict(
        self, entity_type: Entity, canonical: bytes, restore_value: bytes, canonical_version: int
    ) -> int:
        if self._sealed:
            raise VaultError() from None
        _validate_type(entity_type)
        _validate_number(canonical_version)
        _validate_value(canonical)
        _validate_restore_representation(entity_type, restore_value, canonical_version)
        number = self._floors.get(entity_type, 0) + 1
        mapping = _Mapping(entity_type, number, canonical_version, canonical, restore_value)
        identity = mapping.identity()
        existing = self._numbers.get(identity)
        if existing is not None:
            self._used.add((entity_type, existing))
            return existing
        _validate_number(number)
        size = len(canonical) + len(restore_value)
        if (
            len(self._numbers) >= self._max_entries
            or self._bytes + size > self._max_bytes
            or self._source.nonce_floor + len(self._pending) >= _MAX_LEASE
        ):
            raise VaultError() from None
        self._pending.append(mapping)
        self._numbers[identity] = number
        self._floors[entity_type] = number
        self._bytes += size
        self._used.add((entity_type, number))
        return number

    def _mint_from_authenticated_date(
        self,
        *,
        source: bytes,
        target: bytes,
        version: int,
        restore_value: bytes,
        generation_id: str,
    ) -> int:
        if generation_id != self._source.generation_id or not any(
            ("DATE", v, source, restore_value) in self._numbers
            for v in (2, EXACT_CANONICAL_VERSION)
        ):
            raise VaultError() from None
        return self.mint_or_reuse(
            "DATE", canonical=target, restore_value=restore_value, canonical_version=version
        )

    def materialize(
        self,
        *,
        session_id: str | None = None,
        metadata: tuple[HandleMetadata, ...] = (),
    ) -> VaultRevision:
        with self._lock:
            if self._sealed:
                raise VaultError() from None
            self._sealed = True
            issued: list[tuple[Entity, int, HandleMetadata]] = []
            if session_id is not None:
                by_token = {
                    f"[{entity}_{number}]": (entity, number) for entity, number in self._used
                }
                seen: set[str] = set()
                for item in metadata:
                    if (
                        type(item) is not HandleMetadata
                        or item.session_id != session_id
                        or item.handle_token not in by_token
                        or item.handle_token in seen
                        or not _valid_provenance(item.origin_entry_id)
                    ):
                        raise VaultError() from None
                    entity, number = by_token[item.handle_token]
                    minimum = (
                        Confidentiality.INTERNAL
                        if entity in _ANALYTICAL
                        else Confidentiality.CONFIDENTIAL
                    )
                    if item.entity_type != entity or item.confidentiality < minimum:
                        raise VaultError() from None
                    seen.add(item.handle_token)
                    issued.append((entity, number, item))
                if seen != by_token.keys():
                    raise VaultError() from None
            elif metadata:
                raise VaultError() from None
            return self._storage._materialize(self._source, tuple(self._pending), tuple(issued))


def _valid_provenance(value: object) -> bool:
    if type(value) is not str or not value.strip() or len(value) > _MAX_PROVENANCE_LENGTH:
        return False
    try:
        return b"\x00" not in value.encode("utf-8")
    except UnicodeError:
        return False
