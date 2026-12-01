"""SQLite STRICT schema for append-only WAL ledger with triggers."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

# SQLite pragmas for append-only durability (mirror vault conventions)
_PRAGMAS = (
    "PRAGMA journal_mode=WAL;",
    "PRAGMA synchronous=FULL;",
    "PRAGMA foreign_keys=ON;",
    "PRAGMA busy_timeout=1000;",
)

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
    status TEXT NOT NULL CHECK (status IN ('AWAITING_APPROVAL', 'DISPATCHED', 'COMMITTED', 'UNCERTAIN', 'FAILED', 'COMPENSATED', 'COMPENSATION_CONFLICT', 'COMPENSATION_FAILED', 'DENIED')),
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

# Index for in-flight retry lookups
_INFLIGHT_INDEX = """
CREATE INDEX IF NOT EXISTS idx_inflight_retry
ON wal_entries(session_id, jsonrpc_req_id, reversibility_class, status)
WHERE status IN ('AWAITING_APPROVAL', 'DISPATCHED')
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
    """Initialize ledger database with schema and triggers.

    Args:
        db_path: Path to ledger.db file

    Raises:
        LedgerError: If schema initialization fails
    """
    with closing(sqlite3.connect(db_path)) as conn:
        # Apply pragmas
        for pragma in _PRAGMAS:
            conn.execute(pragma)

        # Create tables
        conn.execute(_WAL_ENTRIES_TABLE)
        conn.execute(_TRANSACTIONS_TABLE)
        conn.execute(_APPROVALS_TABLE)
        conn.execute(_TRUSTED_CONTACTS_TABLE)
        conn.execute(_CHECKPOINTS_TABLE)

        # Create triggers
        conn.execute(_REJECT_UPDATE_TRIGGER)
        conn.execute(_REJECT_DELETE_TRIGGER)

        # Create indexes
        conn.execute(_INFLIGHT_INDEX)
        conn.execute(_DUPLICATE_INDEX)
        conn.execute(_APPROVAL_INDEX)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_request_entry ON wal_entries(request_entry_id, seq_no)"
        )

        conn.commit()


def get_connection(db_path: Path) -> sqlite3.Connection:
    """Get a connection to ledger database with pragmas applied.

    Args:
        db_path: Path to ledger.db file

    Returns:
        SQLite connection with pragmas applied
    """
    conn = sqlite3.connect(db_path, timeout=1.0)
    conn.row_factory = sqlite3.Row
    try:
        for pragma in _PRAGMAS:
            conn.execute(pragma)
    except sqlite3.Error:
        conn.close()
        raise
    return conn
