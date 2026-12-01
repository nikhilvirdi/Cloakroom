"""LedgerStore implementing LedgerPort with append-only signed WAL."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from threading import Lock
from time import time
from typing import Any
from uuid import uuid4

from cloakroom.errors import LedgerError
from cloakroom.ledger.schema import get_connection, initialize_ledger_db
from cloakroom.ledger.signing import compute_entry_hash, sign_entry
from cloakroom.ledger.signing import verify_chain as _verify_chain
from cloakroom.ports.types import ReversibilityClass, WalEntry, WalStatus


class LedgerStore:
    """Append-only signed WAL ledger with crash recovery."""

    def __init__(self, db_path: Path | None = None) -> None:
        """Initialize ledger store.

        Args:
            db_path: Path to ledger.db file (defaults to ~/.cloak/ledger.db)
        """
        if db_path is None:
            from cloakroom.vault._owner import _profile_directory

            db_path = _profile_directory() / "ledger.db"

        self._db_path = db_path
        self._lock = Lock()

        # Initialize schema if needed
        if not db_path.exists():
            db_path.parent.mkdir(parents=True, exist_ok=True)
            initialize_ledger_db(db_path)

    def check_inflight_retry(self, session_id: str, jsonrpc_req_id: str) -> WalEntry | None:
        """Check for in-flight retry by JSON-RPC request ID.

        Only applies to mutating classes R2-R4; R0 always returns None.

        Args:
            session_id: Session identifier
            jsonrpc_req_id: JSON-RPC request ID

        Returns:
            Existing WalEntry if found, None otherwise
        """
        with get_connection(self._db_path) as conn:
            cursor = conn.execute(
                """
                SELECT * FROM wal_entries
                WHERE session_id = ? AND jsonrpc_req_id = ?
                  AND reversibility_class IN ('R2', 'R3', 'R4')
                  AND status IN ('AWAITING_APPROVAL', 'DISPATCHED')
                ORDER BY seq_no DESC
                LIMIT 1
                """,
                (session_id, jsonrpc_req_id),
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
        with get_connection(self._db_path) as conn:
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

    def append_transition(self, draft: dict[str, Any]) -> WalEntry:
        """Append new entry with monotonic seq_no and hash chain.

        Args:
            draft: Entry draft dictionary with required fields

        Returns:
            Signed WalEntry with seq_no, hash chain, and signature

        Raises:
            LedgerError: If draft is invalid or durability flush fails
        """
        with self._lock:
            conn = get_connection(self._db_path)
            try:
                # BEGIN IMMEDIATE for monotonic seq_no allocation
                conn.execute("BEGIN IMMEDIATE")

                # Get prev_hash from latest entry
                cursor = conn.execute(
                    "SELECT entry_hash FROM wal_entries ORDER BY seq_no DESC LIMIT 1"
                )
                row = cursor.fetchone()
                prev_hash = row["entry_hash"] if row else ("0" * 64)

                # Generate entry_id if not provided
                entry_id = draft.get("entry_id", uuid4().hex)

                # Compute entry_hash
                status = draft["status"]
                entry_hash = compute_entry_hash(
                    seq_no=0,  # Will be assigned by AUTOINCREMENT
                    entry_id=entry_id,
                    session_id=draft["session_id"],
                    tx_id=draft["tx_id"],
                    jsonrpc_req_id=draft["jsonrpc_req_id"],
                    tool_id=draft["tool_id"],
                    status=status,
                    prev_hash=prev_hash,
                )

                # Sign entry
                entry_signature = sign_entry(entry_hash)

                # Insert entry
                cursor = conn.execute(
                    """
                    INSERT INTO wal_entries (
                        entry_id, session_id, tx_id, jsonrpc_req_id, traceparent,
                        semantic_dedup_key, tool_id, structural_schema_hash, binding_hash,
                        reversibility_class, sink_class, taint_sources_in, taint_sources_out,
                        cloaked_args_json, cloaked_result_json, hydrated_payload_hash,
                        pre_snapshot_ref, pre_checksum, post_checksum, status,
                        prev_hash, entry_hash, entry_signature
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_id,
                        draft["session_id"],
                        draft["tx_id"],
                        draft["jsonrpc_req_id"],
                        draft["traceparent"],
                        draft.get("semantic_dedup_key"),
                        draft["tool_id"],
                        draft["structural_schema_hash"],
                        draft["binding_hash"],
                        draft["reversibility_class"],
                        draft["sink_class"],
                        json.dumps(draft.get("taint_sources_in", [])),
                        json.dumps(draft.get("taint_sources_out", [])),
                        draft["cloaked_args_json"],
                        draft.get("cloaked_result_json"),
                        draft.get("hydrated_payload_hash"),
                        draft.get("pre_snapshot_ref"),
                        draft.get("pre_checksum"),
                        draft.get("post_checksum"),
                        status,
                        prev_hash,
                        entry_hash,
                        entry_signature,
                    ),
                )

                # Note: We cannot UPDATE due to append-only triggers, so we need to
                # compute the correct hash upfront.
                # We'll query for the next seq_no before inserting.

                conn.rollback()
                conn.close()

                # Restart with correct seq_no prediction
                conn = get_connection(self._db_path)
                conn.execute("BEGIN IMMEDIATE")

                # Get next seq_no
                cursor = conn.execute(
                    "SELECT COALESCE(MAX(seq_no), 0) + 1 AS next_seq FROM wal_entries"
                )
                next_seq = cursor.fetchone()["next_seq"]

                # Get prev_hash
                cursor = conn.execute(
                    "SELECT entry_hash FROM wal_entries ORDER BY seq_no DESC LIMIT 1"
                )
                row = cursor.fetchone()
                prev_hash = row["entry_hash"] if row else ("0" * 64)

                # Compute correct entry_hash with known seq_no
                entry_hash = compute_entry_hash(
                    seq_no=next_seq,
                    entry_id=entry_id,
                    session_id=draft["session_id"],
                    tx_id=draft["tx_id"],
                    jsonrpc_req_id=draft["jsonrpc_req_id"],
                    tool_id=draft["tool_id"],
                    status=status,
                    prev_hash=prev_hash,
                )
                entry_signature = sign_entry(entry_hash)

                # Insert with correct hash
                conn.execute(
                    """
                    INSERT INTO wal_entries (
                        entry_id, session_id, tx_id, jsonrpc_req_id, traceparent,
                        semantic_dedup_key, tool_id, structural_schema_hash, binding_hash,
                        reversibility_class, sink_class, taint_sources_in, taint_sources_out,
                        cloaked_args_json, cloaked_result_json, hydrated_payload_hash,
                        pre_snapshot_ref, pre_checksum, post_checksum, status,
                        prev_hash, entry_hash, entry_signature
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_id,
                        draft["session_id"],
                        draft["tx_id"],
                        draft["jsonrpc_req_id"],
                        draft["traceparent"],
                        draft.get("semantic_dedup_key"),
                        draft["tool_id"],
                        draft["structural_schema_hash"],
                        draft["binding_hash"],
                        draft["reversibility_class"],
                        draft["sink_class"],
                        json.dumps(draft.get("taint_sources_in", [])),
                        json.dumps(draft.get("taint_sources_out", [])),
                        draft["cloaked_args_json"],
                        draft.get("cloaked_result_json"),
                        draft.get("hydrated_payload_hash"),
                        draft.get("pre_snapshot_ref"),
                        draft.get("pre_checksum"),
                        draft.get("post_checksum"),
                        status,
                        prev_hash,
                        entry_hash,
                        entry_signature,
                    ),
                )

                # Explicit durability flush
                conn.commit()

                # Fetch the inserted entry
                cursor = conn.execute("SELECT * FROM wal_entries WHERE entry_id = ?", (entry_id,))
                row = cursor.fetchone()
                conn.close()

                return self._row_to_entry(row)

            except Exception as e:
                conn.rollback()
                conn.close()
                raise LedgerError() from e

    def transition_status(self, entry_id: str, new_status: WalStatus, **fields: Any) -> WalEntry:
        """Transition entry status with optional field updates.

        Note: This creates a NEW entry with updated status to maintain append-only property.

        Args:
            entry_id: Entry identifier
            new_status: Target WalStatus
            **fields: Optional field updates (e.g., cloaked_result_json)

        Returns:
            Updated WalEntry with new signature

        Raises:
            LedgerError: If transition is invalid or entry not found
        """
        with self._lock:
            conn = get_connection(self._db_path)
            try:
                # Fetch existing entry
                cursor = conn.execute("SELECT * FROM wal_entries WHERE entry_id = ?", (entry_id,))
                row = cursor.fetchone()
                if row is None:
                    raise LedgerError()

                # Build draft for new entry with updated status
                draft = {
                    "entry_id": uuid4().hex,  # New entry_id for the transition
                    "session_id": row["session_id"],
                    "tx_id": row["tx_id"],
                    "jsonrpc_req_id": row["jsonrpc_req_id"],
                    "traceparent": row["traceparent"],
                    "semantic_dedup_key": row["semantic_dedup_key"],
                    "tool_id": row["tool_id"],
                    "structural_schema_hash": row["structural_schema_hash"],
                    "binding_hash": row["binding_hash"],
                    "reversibility_class": row["reversibility_class"],
                    "sink_class": row["sink_class"],
                    "taint_sources_in": json.loads(row["taint_sources_in"]),
                    "taint_sources_out": json.loads(row["taint_sources_out"]),
                    "cloaked_args_json": row["cloaked_args_json"],
                    "cloaked_result_json": fields.get(
                        "cloaked_result_json", row["cloaked_result_json"]
                    ),
                    "hydrated_payload_hash": row["hydrated_payload_hash"],
                    "pre_snapshot_ref": row["pre_snapshot_ref"],
                    "pre_checksum": row["pre_checksum"],
                    "post_checksum": fields.get("post_checksum", row["post_checksum"]),
                    "status": new_status,
                }

                conn.close()

                # Append as new entry
                return self.append_transition(draft)

            except Exception as e:
                conn.close()
                raise LedgerError() from e

    def recover_on_startup(self) -> list[WalEntry]:
        """Recover uncertain states on daemon startup.

        Transitions:
        - DISPATCHED → UNCERTAIN (never auto-retry)
        - Expired AWAITING_APPROVAL → DENIED

        Returns:
            List of recovered entries requiring operator attention
        """
        recovered = []
        current_time = time()

        with self._lock:
            conn = get_connection(self._db_path)
            try:
                # Find DISPATCHED entries
                cursor = conn.execute(
                    "SELECT * FROM wal_entries WHERE status = 'DISPATCHED' ORDER BY seq_no"
                )
                dispatched = cursor.fetchall()

                # Find expired AWAITING_APPROVAL entries
                cursor = conn.execute(
                    """
                    SELECT e.* FROM wal_entries e
                    JOIN approvals a ON e.entry_id = a.entry_id
                    WHERE e.status = 'AWAITING_APPROVAL' AND a.expires_at < ?
                    ORDER BY e.seq_no
                    """,
                    (current_time,),
                )
                expired = cursor.fetchall()

                conn.close()

                # Transition DISPATCHED → UNCERTAIN
                for row in dispatched:
                    entry = self.transition_status(row["entry_id"], WalStatus.UNCERTAIN)
                    recovered.append(entry)

                # Transition expired approvals → DENIED
                for row in expired:
                    entry = self.transition_status(row["entry_id"], WalStatus.DENIED)
                    recovered.append(entry)

                return recovered

            except Exception as e:
                conn.close()
                raise LedgerError() from e

    def verify_chain(self) -> tuple[bool, str | None]:
        """Verify complete ledger hash chain and signatures.

        Returns:
            Tuple of (is_valid, error_message)
        """
        with get_connection(self._db_path) as conn:
            cursor = conn.execute("SELECT * FROM wal_entries ORDER BY seq_no")
            entries = [dict(row) for row in cursor.fetchall()]

        return _verify_chain(entries)

    def get_trusted_contacts(self) -> frozenset[str]:
        """Retrieve user-promoted trusted contact addresses.

        Returns:
            Frozen set of trusted contact identifiers
        """
        with get_connection(self._db_path) as conn:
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
        with self._lock:
            conn = get_connection(self._db_path)
            try:
                conn.execute(
                    """
                    INSERT INTO trusted_contacts (address, promoted_by)
                    VALUES (?, ?)
                    """,
                    (address, approver),
                )
                conn.commit()
                conn.close()
            except sqlite3.IntegrityError:
                conn.close()
                # Already trusted - this is idempotent, so don't raise
                pass
            except Exception as e:
                conn.close()
                raise LedgerError() from e

    def _row_to_entry(self, row: sqlite3.Row) -> WalEntry:
        """Convert SQLite row to WalEntry."""
        return WalEntry(
            seq_no=row["seq_no"],
            entry_id=row["entry_id"],
            session_id=row["session_id"],
            tx_id=row["tx_id"],
            jsonrpc_req_id=row["jsonrpc_req_id"],
            traceparent=row["traceparent"],
            semantic_dedup_key=row["semantic_dedup_key"],
            tool_id=row["tool_id"],
            structural_schema_hash=row["structural_schema_hash"],
            binding_hash=row["binding_hash"],
            reversibility_class=ReversibilityClass(row["reversibility_class"]),
            sink_class=row["sink_class"],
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
