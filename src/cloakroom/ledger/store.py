"""LedgerStore implementing LedgerPort with append-only signed WAL."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from time import time
from typing import Any
from uuid import uuid4

from cloakroom.configuration.paths import RuntimePaths
from cloakroom.errors import LedgerError
from cloakroom.ledger.schema import get_connection, initialize_ledger_db
from cloakroom.ledger.signing import compute_entry_hash, sign_entry
from cloakroom.ledger.signing import verify_chain as _verify_chain
from cloakroom.ports.types import RequestId, ReversibilityClass, SinkClass, WalEntry, WalStatus

_TRANSITIONS = {
    WalStatus.AWAITING_APPROVAL: (WalStatus.DISPATCHED, WalStatus.DENIED),
    WalStatus.DISPATCHED: (WalStatus.COMMITTED, WalStatus.UNCERTAIN, WalStatus.FAILED),
    WalStatus.UNCERTAIN: (WalStatus.COMMITTED, WalStatus.FAILED),
    WalStatus.COMMITTED: (
        WalStatus.COMPENSATED,
        WalStatus.COMPENSATION_CONFLICT,
        WalStatus.COMPENSATION_FAILED,
    ),
}


class LedgerStore:
    """Append-only signed WAL ledger with crash recovery."""

    def __init__(self, db_path: Path | None = None) -> None:
        """Initialize ledger store.

        Args:
            db_path: Path to ledger.db file (defaults to ~/.cloak/ledger.db)
        """
        if db_path is None:
            db_path = RuntimePaths().ledger_db

        self._db_path = db_path

        # Initialize schema if needed
        if not db_path.exists():
            db_path.parent.mkdir(parents=True, exist_ok=True)
            initialize_ledger_db(db_path)

    def check_inflight_retry(self, session_id: str, jsonrpc_req_id: RequestId) -> WalEntry | None:
        """Check for in-flight retry by JSON-RPC request ID.

        Only applies to mutating classes R2-R4; R0 always returns None.

        Args:
            session_id: Session identifier
            jsonrpc_req_id: JSON-RPC request ID

        Returns:
            Existing WalEntry if found, None otherwise
        """
        with closing(get_connection(self._db_path)) as conn:
            cursor = conn.execute(
                """
                SELECT e.* FROM wal_entries e
                WHERE session_id = ? AND jsonrpc_req_id = ?
                  AND reversibility_class IN ('R2', 'R3', 'R4')
                  AND status IN ('AWAITING_APPROVAL', 'DISPATCHED', 'UNCERTAIN')
                  AND NOT EXISTS (
                      SELECT 1 FROM wal_entries latest
                      WHERE latest.request_entry_id = COALESCE(e.request_entry_id, e.entry_id)
                      AND latest.seq_no > e.seq_no
                  )
                ORDER BY seq_no DESC
                LIMIT 1
                """,
                (session_id, json.dumps(jsonrpc_req_id)),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return self._row_to_entry(row)

    def check_post_commit_duplicate(self, semantic_dedup_key: str) -> WalEntry | None:
        """Check for post-commit duplicate by semantic dedup key.

        Args:
            semantic_dedup_key: Semantic deduplication key

        Returns:
            Committed WalEntry if duplicate found, None otherwise
        """
        with closing(get_connection(self._db_path)) as conn:
            cursor = conn.execute(
                """
                SELECT * FROM wal_entries
                WHERE semantic_dedup_key = ? AND status = 'COMMITTED'
                ORDER BY seq_no DESC
                LIMIT 1
                """,
                (semantic_dedup_key,),
            )
            row = cursor.fetchone()
            if row is None:
                return None
            return self._row_to_entry(row)

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        with closing(get_connection(self._db_path)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def append_transition(self, draft: dict[str, Any]) -> WalEntry:
        """Append a signed event and validate its receipt before committing."""
        try:
            with self._write() as conn:
                return self._append(conn, draft)
        except (KeyError, ValueError, TypeError, sqlite3.Error):
            raise LedgerError() from None

    def _append(self, conn: sqlite3.Connection, draft: dict[str, Any]) -> WalEntry:
        tail = conn.execute(
            "SELECT seq_no, entry_hash FROM wal_entries ORDER BY seq_no DESC LIMIT 1"
        ).fetchone()
        request_id = draft["jsonrpc_req_id"]
        if type(request_id) not in (str, int):
            raise LedgerError() from None
        now = time()
        row = {
            "seq_no": tail["seq_no"] + 1 if tail else 1,
            "entry_id": draft.get("entry_id", uuid4().hex),
            "request_entry_id": draft.get("request_entry_id"),
            "session_id": draft["session_id"],
            "tx_id": draft["tx_id"],
            "jsonrpc_req_id": json.dumps(request_id),
            "traceparent": draft["traceparent"],
            "semantic_dedup_key": draft.get("semantic_dedup_key"),
            "tool_id": draft["tool_id"],
            "structural_schema_hash": draft["structural_schema_hash"],
            "binding_hash": draft["binding_hash"],
            "reversibility_class": ReversibilityClass(draft["reversibility_class"]).value,
            "sink_class": SinkClass(draft["sink_class"]).value,
            "taint_sources_in": json.dumps(draft.get("taint_sources_in", [])),
            "taint_sources_out": json.dumps(draft.get("taint_sources_out", [])),
            "cloaked_args_json": draft["cloaked_args_json"],
            "cloaked_result_json": draft.get("cloaked_result_json"),
            "hydrated_payload_hash": draft.get("hydrated_payload_hash"),
            "pre_snapshot_ref": draft.get("pre_snapshot_ref"),
            "pre_checksum": draft.get("pre_checksum"),
            "post_checksum": draft.get("post_checksum"),
            "status": WalStatus(draft["status"]).value,
            "prev_hash": tail["entry_hash"] if tail else "0" * 64,
            "created_at": now,
            "updated_at": now,
        }
        row["entry_hash"] = compute_entry_hash(row)
        row["entry_signature"] = sign_entry(row["entry_hash"])
        columns = ", ".join(row)
        parameters = ", ".join("?" for _ in row)
        persisted = conn.execute(
            f"INSERT INTO wal_entries ({columns}) VALUES ({parameters}) RETURNING *",
            tuple(row.values()),
        ).fetchone()
        return self._row_to_entry(persisted)

    def transition_status(self, entry_id: str, new_status: WalStatus, **fields: Any) -> WalEntry:
        """Append the next allowed event from the current receipt."""
        try:
            with self._write() as conn:
                row = conn.execute(
                    "SELECT * FROM wal_entries WHERE entry_id = ?", (entry_id,)
                ).fetchone()
                if (
                    row is None
                    or conn.execute(
                        "SELECT 1 FROM wal_entries WHERE request_entry_id = ? AND seq_no > ?",
                        (row["request_entry_id"] or entry_id, row["seq_no"]),
                    ).fetchone()
                ):
                    raise LedgerError() from None
                return self._transition(conn, row, new_status, fields)
        except (ValueError, TypeError, sqlite3.Error):
            raise LedgerError() from None

    def _transition(
        self, conn: sqlite3.Connection, row: sqlite3.Row, target: WalStatus, fields: dict[str, Any]
    ) -> WalEntry:
        if target not in _TRANSITIONS.get(WalStatus(row["status"]), ()):
            raise LedgerError() from None
        if fields.keys() - {"cloaked_result_json", "post_checksum"}:
            raise LedgerError() from None
        draft = dict(row)
        draft.update(fields)
        draft.update(
            entry_id=uuid4().hex,
            request_entry_id=row["request_entry_id"] or row["entry_id"],
            jsonrpc_req_id=json.loads(row["jsonrpc_req_id"]),
            taint_sources_in=json.loads(row["taint_sources_in"]),
            taint_sources_out=json.loads(row["taint_sources_out"]),
            status=target,
        )
        return self._append(conn, draft)

    def recover_on_startup(self) -> list[WalEntry]:
        """Append one recovery event per currently dispatched or expired request."""
        try:
            with self._write() as conn:
                rows = conn.execute(
                    """
                    SELECT e.* FROM wal_entries e
                    WHERE (e.status = 'DISPATCHED' OR (
                        e.status = 'AWAITING_APPROVAL' AND EXISTS (
                            SELECT 1 FROM approvals a
                            WHERE a.entry_id = e.entry_id AND a.expires_at <= ?
                        )
                    )) AND NOT EXISTS (
                        SELECT 1 FROM wal_entries latest
                        WHERE latest.request_entry_id = COALESCE(e.request_entry_id, e.entry_id)
                        AND latest.seq_no > e.seq_no
                    )
                    ORDER BY e.seq_no
                    """,
                    (time(),),
                ).fetchall()
                return [
                    self._transition(
                        conn,
                        row,
                        WalStatus.UNCERTAIN if row["status"] == "DISPATCHED" else WalStatus.DENIED,
                        {},
                    )
                    for row in rows
                ]
        except (ValueError, TypeError, sqlite3.Error):
            raise LedgerError() from None

    def verify_chain(self) -> tuple[bool, str | None]:
        """Verify complete ledger hash chain and signatures.

        Returns:
            Tuple of (is_valid, error_message)
        """
        with closing(get_connection(self._db_path)) as conn:
            cursor = conn.execute("SELECT * FROM wal_entries ORDER BY seq_no")
            entries = [dict(row) for row in cursor.fetchall()]

        return _verify_chain(entries)

    def get_trusted_contacts(self) -> frozenset[str]:
        """Retrieve user-promoted trusted contact addresses.

        Returns:
            Frozen set of trusted contact identifiers
        """
        with closing(get_connection(self._db_path)) as conn:
            cursor = conn.execute("SELECT address FROM trusted_contacts")
            return frozenset(row["address"] for row in cursor.fetchall())

    def promote_trusted_contact(self, address: str, approver: str) -> None:
        """Promote contact to trusted status (user action only).

        Args:
            address: Contact address to promote
            approver: User identity performing promotion

        Raises:
            LedgerError: If address is invalid or already trusted
        """
        try:
            with self._write() as conn:
                conn.execute(
                    """
                    INSERT INTO trusted_contacts (address, promoted_by)
                    VALUES (?, ?) ON CONFLICT(address) DO NOTHING
                    """,
                    (address, approver),
                )
        except sqlite3.Error:
            raise LedgerError() from None

    def _row_to_entry(self, row: sqlite3.Row) -> WalEntry:
        """Convert SQLite row to WalEntry."""
        return WalEntry(
            seq_no=row["seq_no"],
            entry_id=row["entry_id"],
            session_id=row["session_id"],
            tx_id=row["tx_id"],
            jsonrpc_req_id=json.loads(row["jsonrpc_req_id"]),
            traceparent=row["traceparent"],
            semantic_dedup_key=row["semantic_dedup_key"],
            tool_id=row["tool_id"],
            structural_schema_hash=row["structural_schema_hash"],
            binding_hash=row["binding_hash"],
            reversibility_class=ReversibilityClass(row["reversibility_class"]),
            sink_class=SinkClass(row["sink_class"]),
            taint_sources_in=tuple(json.loads(row["taint_sources_in"])),
            taint_sources_out=tuple(json.loads(row["taint_sources_out"])),
            cloaked_args_json=row["cloaked_args_json"],
            cloaked_result_json=row["cloaked_result_json"],
            hydrated_payload_hash=row["hydrated_payload_hash"],
            pre_snapshot_ref=row["pre_snapshot_ref"],
            pre_checksum=row["pre_checksum"],
            post_checksum=row["post_checksum"],
            status=WalStatus(row["status"]),
            prev_hash=row["prev_hash"],
            entry_hash=row["entry_hash"],
            entry_signature=row["entry_signature"],
        )
