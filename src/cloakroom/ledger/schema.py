"""SQLite STRICT schema for append-only WAL ledger with triggers."""

from __future__ import annotations

import os
import sqlite3
import stat
import time
from contextlib import closing, suppress
from pathlib import Path

# SQLite pragmas for append-only durability (mirror vault conventions)
_PRAGMAS = (
    "PRAGMA journal_mode=WAL;",
    "PRAGMA synchronous=FULL;",
    "PRAGMA trusted_schema=OFF;",
    "PRAGMA foreign_keys=ON;",
    "PRAGMA recursive_triggers=ON;",
    "PRAGMA busy_timeout=1000;",
)

# Opening right after a hard kill can fail transiently (see ``get_connection``).
_OPEN_ATTEMPTS = 40
_OPEN_RETRY_SECONDS = 0.1

# Append-only WAL entries table
_WAL_ENTRIES_TABLE = """
CREATE TABLE IF NOT EXISTS wal_entries (
    seq_no INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id TEXT NOT NULL UNIQUE CHECK (length(entry_id) = 32),
    request_entry_id TEXT REFERENCES wal_entries(entry_id),
    session_id TEXT NOT NULL CHECK (length(session_id) > 0),
    tx_id TEXT NOT NULL CHECK (length(tx_id) > 0),
    jsonrpc_req_id TEXT NOT NULL CHECK (length(jsonrpc_req_id) > 0),
    traceparent TEXT NOT NULL CHECK (length(traceparent) > 0),
    semantic_dedup_key TEXT,
    tool_id TEXT NOT NULL CHECK (length(tool_id) > 0),
    structural_schema_hash TEXT NOT NULL CHECK (length(structural_schema_hash) = 64),
    binding_hash TEXT NOT NULL CHECK (length(binding_hash) = 64),
    reversibility_class TEXT NOT NULL CHECK (reversibility_class IN ('R0', 'R1', 'R2', 'R3', 'R4')),
    sink_class TEXT NOT NULL CHECK (sink_class IN ('LOCAL_CLOSED', 'LOCAL_DEVICE', 'OPEN_WORLD', 'EXTERNAL_RECIPIENT')),
    taint_sources_in TEXT NOT NULL,
    taint_sources_out TEXT NOT NULL,
    cloaked_args_json TEXT NOT NULL,
    cloaked_result_json TEXT,
    hydrated_payload_hash TEXT CHECK (length(hydrated_payload_hash) = 64 OR hydrated_payload_hash IS NULL),
    pre_snapshot_ref TEXT,
    pre_checksum TEXT,
    post_checksum TEXT,
    execution_json TEXT,
    status TEXT NOT NULL CHECK (status IN ('RESERVED', 'APPROVED', 'AWAITING_APPROVAL', 'DISPATCHED', 'COMMITTED', 'UNCERTAIN', 'FAILED', 'COMPENSATED', 'COMPENSATION_CONFLICT', 'COMPENSATION_FAILED', 'DENIED')),
    prev_hash TEXT NOT NULL CHECK (length(prev_hash) = 64),
    entry_hash TEXT NOT NULL CHECK (length(entry_hash) = 64),
    entry_signature BLOB NOT NULL CHECK (length(entry_signature) > 0),
    created_at REAL NOT NULL DEFAULT (unixepoch('subsec')),
    updated_at REAL NOT NULL DEFAULT (unixepoch('subsec'))
) STRICT
"""

# Transactions tracking table
_TRANSACTIONS_TABLE = """
CREATE TABLE IF NOT EXISTS transactions (
    tx_id TEXT PRIMARY KEY CHECK (length(tx_id) > 0),
    session_id TEXT NOT NULL CHECK (length(session_id) > 0),
    created_at REAL NOT NULL DEFAULT (unixepoch('subsec'))
) STRICT
"""

# Approvals tracking table
_APPROVALS_TABLE = """
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY CHECK (length(approval_id) = 32),
    entry_id TEXT NOT NULL REFERENCES wal_entries(entry_id),
    requested_at REAL NOT NULL DEFAULT (unixepoch('subsec')),
    expires_at REAL NOT NULL,
    approved_at REAL,
    approved_by TEXT,
    denied_at REAL,
    denied_by TEXT,
    CHECK ((approved_at IS NULL) OR (denied_at IS NULL))
) STRICT
"""

# Trusted contacts table (kernel-owned, user-promoted only)
_TRUSTED_CONTACTS_TABLE = """
CREATE TABLE IF NOT EXISTS trusted_contacts (
    address TEXT PRIMARY KEY CHECK (length(address) > 0),
    promoted_by TEXT NOT NULL CHECK (length(promoted_by) > 0),
    promoted_at REAL NOT NULL DEFAULT (unixepoch('subsec'))
) STRICT
"""

# Checkpoints table for external anchoring
_CHECKPOINTS_TABLE = """
CREATE TABLE IF NOT EXISTS checkpoints (
    checkpoint_id INTEGER PRIMARY KEY AUTOINCREMENT,
    seq_no INTEGER NOT NULL REFERENCES wal_entries(seq_no),
    ledger_hash TEXT NOT NULL CHECK (length(ledger_hash) = 64),
    anchor_proof TEXT,
    created_at REAL NOT NULL DEFAULT (unixepoch('subsec'))
) STRICT
"""

# Append-only trigger: reject UPDATE on finalized wal_entries
_REJECT_UPDATE_TRIGGER = """
CREATE TRIGGER IF NOT EXISTS reject_wal_entries_update
BEFORE UPDATE ON wal_entries
BEGIN
    SELECT RAISE(ABORT, 'WAL entries are append-only: UPDATE forbidden');
END
"""

# Append-only trigger: reject DELETE on finalized wal_entries
_REJECT_DELETE_TRIGGER = """
CREATE TRIGGER IF NOT EXISTS reject_wal_entries_delete
BEFORE DELETE ON wal_entries
BEGIN
    SELECT RAISE(ABORT, 'WAL entries are append-only: DELETE forbidden');
END
"""

# SQLite REPLACE can skip DELETE triggers in external connections.
_REJECT_REPLACE_TRIGGER = """
CREATE TRIGGER IF NOT EXISTS reject_wal_entries_replace
BEFORE INSERT ON wal_entries
WHEN EXISTS (SELECT 1 FROM wal_entries WHERE seq_no = NEW.seq_no OR entry_id = NEW.entry_id)
BEGIN
    SELECT RAISE(ABORT, 'WAL entries are append-only: REPLACE forbidden');
END
"""

# Index for in-flight retry lookups
_INFLIGHT_INDEX = """
CREATE INDEX IF NOT EXISTS idx_inflight_retry
ON wal_entries(session_id, jsonrpc_req_id, reversibility_class, status)
WHERE status IN ('RESERVED', 'AWAITING_APPROVAL', 'APPROVED', 'DISPATCHED', 'UNCERTAIN')
"""

# Index for post-commit duplicate lookups
_DUPLICATE_INDEX = """
CREATE INDEX IF NOT EXISTS idx_post_commit_duplicate
ON wal_entries(semantic_dedup_key, status)
WHERE semantic_dedup_key IS NOT NULL AND status = 'COMMITTED'
"""

# Index for approvals by entry
_APPROVAL_INDEX = """
CREATE INDEX IF NOT EXISTS idx_approvals_by_entry
ON approvals(entry_id, expires_at)
"""


def initialize_ledger_db(db_path: Path) -> None:
    """Create the schema or migrate signed rows without changing their bytes."""
    with suppress(FileExistsError):
        os.close(os.open(db_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with closing(get_connection(db_path)) as conn:
        if conn.execute("PRAGMA user_version").fetchone()[0] == 1:
            return
        conn.execute("PRAGMA foreign_keys = OFF")
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 1:
                return
            if version != 0:
                raise sqlite3.DatabaseError("Unsupported ledger schema.")
            columns = [row[1] for row in conn.execute("PRAGMA table_info(wal_entries)")]
            if columns:
                # Column names come from the schema, and must be SQLite identifiers.
                if any(not name.isascii() or not name.isidentifier() for name in columns):
                    raise sqlite3.DatabaseError("Invalid ledger schema.")
                names = ", ".join(f'"{name}"' for name in columns)
                conn.execute(_WAL_ENTRIES_TABLE.replace("wal_entries (", "wal_entries_next (", 1))
                conn.execute(
                    f"INSERT INTO wal_entries_next ({names}) SELECT {names} FROM wal_entries"
                )
                conn.execute("DROP TABLE wal_entries")
                conn.execute("ALTER TABLE wal_entries_next RENAME TO wal_entries")
            else:
                conn.execute(_WAL_ENTRIES_TABLE)
            for statement in (
                _TRANSACTIONS_TABLE,
                _APPROVALS_TABLE,
                _TRUSTED_CONTACTS_TABLE,
                _CHECKPOINTS_TABLE,
                _REJECT_UPDATE_TRIGGER,
                _REJECT_DELETE_TRIGGER,
                _REJECT_REPLACE_TRIGGER,
                _INFLIGHT_INDEX,
                _DUPLICATE_INDEX,
                _APPROVAL_INDEX,
            ):
                conn.execute(statement)
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_request_entry ON wal_entries(request_entry_id, seq_no)"
            )
            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise sqlite3.IntegrityError("Invalid ledger references.")
            conn.execute("PRAGMA user_version = 1")


def get_connection(db_path: Path, *, shared: bool = False) -> sqlite3.Connection:
    """Get a connection to ledger database with pragmas applied.

    Args:
        db_path: Path to ledger.db file
        shared: Allow the connection to be used from more than one thread. The caller then owns
            serialising its use (``LedgerStore`` does, under one lock).

    Returns:
        SQLite connection with pragmas applied
    """
    info = db_path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise sqlite3.DatabaseError("Invalid ledger file.")
    for attempt in range(_OPEN_ATTEMPTS):
        conn = sqlite3.connect(
            db_path.absolute().as_uri() + "?mode=rw",
            timeout=1.0,
            uri=True,
            check_same_thread=not shared,
        )
        conn.row_factory = sqlite3.Row
        try:
            for pragma in _PRAGMAS:
                conn.execute(pragma)
        except sqlite3.OperationalError as error:
            conn.close()
            # A process killed while it held the ledger open leaves its write-ahead log behind.
            # On Windows the first open afterwards can fail for a moment, until the dead
            # process's file locks are released. That is the only error retried, and only briefly.
            if "disk I/O error" not in str(error) or attempt == _OPEN_ATTEMPTS - 1:
                raise
            time.sleep(_OPEN_RETRY_SECONDS)
        except sqlite3.Error:
            conn.close()
            raise
        else:
            return conn
    raise sqlite3.OperationalError("unreachable")  # pragma: no cover
