"""Local finance MCP server over a SQLite claims and payments ledger.

Tools:
- query_claims, query_payments, claim_balance (R0): read the ledger
- record_payment, update_claim_status (R2): local, reversible writes

The database lives inside the server's workspace root. Write tools take the database file name
as a required ``database`` argument and refuse anything but the configured name. That makes the
target an explicit, checkable field, so the gateway can snapshot the database before the write
(binding selector ``$.database``) and undo it afterwards. Every statement is parameterised.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

DATABASE_NAME = "claims.db"
STATUSES = ("OPEN", "SUBMITTED", "PAID", "DISPUTED", "CLOSED")
MAX_RUPEES = 10_000_000

_CLAIM_REF = re.compile(r"[A-Z0-9][A-Z0-9-]{2,31}")
_ACCOUNT = re.compile(r"[0-9]{6,20}")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    claim_ref TEXT PRIMARY KEY,
    patient_name TEXT NOT NULL,
    provider TEXT NOT NULL,
    billed_rupees INTEGER NOT NULL CHECK (billed_rupees > 0),
    status TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_ref TEXT NOT NULL REFERENCES claims(claim_ref),
    paid_rupees INTEGER NOT NULL CHECK (paid_rupees > 0),
    paid_on TEXT NOT NULL,
    account_no TEXT NOT NULL
);
"""


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def seed_database(path: Path, seed: dict[str, Any]) -> None:
    """Create the schema and load seed rows into an empty database (idempotent)."""
    with closing(_connect(path)) as connection, connection:
        connection.executescript(_SCHEMA)
        if connection.execute("SELECT COUNT(*) FROM claims").fetchone()[0]:
            return
        for claim in seed.get("claims", []):
            connection.execute(
                "INSERT INTO claims (claim_ref, patient_name, provider, billed_rupees, status, note)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    claim["claim_ref"],
                    claim["patient_name"],
                    claim["provider"],
                    claim["billed_rupees"],
                    claim["status"],
                    claim.get("note", ""),
                ),
            )
        for payment in seed.get("payments", []):
            connection.execute(
                "INSERT INTO payments (claim_ref, paid_rupees, paid_on, account_no)"
                " VALUES (?, ?, ?, ?)",
                (
                    payment["claim_ref"],
                    payment["paid_rupees"],
                    payment["paid_on"],
                    payment["account_no"],
                ),
            )


def _claim_ref(value: str) -> str:
    if type(value) is not str or _CLAIM_REF.fullmatch(value) is None:
        raise ToolError("Invalid claim reference")
    return value


def create_finance_server(workspace_root: str, seed: dict[str, Any] | None = None) -> MCPServer:
    """Create a finance server whose database is ``<workspace_root>/claims.db``."""
    root = Path(workspace_root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    path = root / DATABASE_NAME
    seed_database(path, seed or {})
    server = MCPServer("finance")

    def rows(sql: str, params: tuple[Any, ...] = ()) -> str:
        try:
            with closing(_connect(path)) as connection:
                return json.dumps([dict(row) for row in connection.execute(sql, params)], indent=2)
        except sqlite3.Error:
            raise ToolError("Ledger query failed") from None

    def require_database(database: str) -> None:
        if database != DATABASE_NAME:
            raise ToolError(f"Unknown database; use {DATABASE_NAME}")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def query_claims(status: str = "") -> str:
        """List claims, optionally only those with one status (R0: read-only)."""
        if status and status not in STATUSES:
            raise ToolError("Unknown status")
        if status:
            return rows("SELECT * FROM claims WHERE status = ? ORDER BY claim_ref", (status,))
        return rows("SELECT * FROM claims ORDER BY claim_ref")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def query_payments(claim_ref: str = "") -> str:
        """List recorded payments, optionally for one claim (R0: read-only)."""
        if claim_ref:
            return rows(
                "SELECT * FROM payments WHERE claim_ref = ? ORDER BY paid_on, id",
                (_claim_ref(claim_ref),),
            )
        return rows("SELECT * FROM payments ORDER BY paid_on, id")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def claim_balance(claim_ref: str) -> str:
        """Billed amount, total paid, and the difference for one claim (R0: read-only)."""
        ref = _claim_ref(claim_ref)
        try:
            with closing(_connect(path)) as connection:
                claim = connection.execute(
                    "SELECT billed_rupees FROM claims WHERE claim_ref = ?", (ref,)
                ).fetchone()
                if claim is None:
                    raise ToolError("Unknown claim")
                paid = connection.execute(
                    "SELECT COALESCE(SUM(paid_rupees), 0) FROM payments WHERE claim_ref = ?", (ref,)
                ).fetchone()[0]
        except sqlite3.Error:
            raise ToolError("Ledger query failed") from None
        return json.dumps(
            {
                "claim_ref": ref,
                "billed_rupees": claim["billed_rupees"],
                "paid_rupees": paid,
                "difference_rupees": paid - claim["billed_rupees"],
            }
        )

    @server.tool()
    def record_payment(
        database: str, claim_ref: str, paid_rupees: int, paid_on: str, account_no: str
    ) -> str:
        """Record a payment against a claim (R2: local, reversible write).

        Args:
            database: Ledger database name; must be claims.db
            claim_ref: Existing claim reference
            paid_rupees: Whole rupees paid, 1 to 10,000,000
            paid_on: ISO date (YYYY-MM-DD)
            account_no: Paying account number, digits only
        """
        require_database(database)
        ref = _claim_ref(claim_ref)
        if type(paid_rupees) is not int or not 0 < paid_rupees <= MAX_RUPEES:
            raise ToolError("Invalid amount")
        try:
            date.fromisoformat(paid_on)
        except (TypeError, ValueError):
            raise ToolError("Invalid date") from None
        if _ACCOUNT.fullmatch(account_no or "") is None:
            raise ToolError("Invalid account number")
        try:
            with closing(_connect(path)) as connection, connection:
                connection.execute(
                    "INSERT INTO payments (claim_ref, paid_rupees, paid_on, account_no)"
                    " VALUES (?, ?, ?, ?)",
                    (ref, paid_rupees, paid_on, account_no),
                )
        except sqlite3.IntegrityError:
            raise ToolError("Unknown claim") from None
        except sqlite3.Error:
            raise ToolError("Failed to record payment") from None
        return f"Recorded payment of Rs {paid_rupees} for {ref}"

    @server.tool()
    def update_claim_status(database: str, claim_ref: str, status: str, note: str = "") -> str:
        """Change a claim's status and note (R2: local, reversible write).

        Args:
            database: Ledger database name; must be claims.db
            claim_ref: Existing claim reference
            status: One of OPEN, SUBMITTED, PAID, DISPUTED, CLOSED
            note: Optional note, up to 500 characters
        """
        require_database(database)
        ref = _claim_ref(claim_ref)
        if status not in STATUSES:
            raise ToolError("Unknown status")
        if type(note) is not str or len(note) > 500:
            raise ToolError("Note is too long")
        try:
            with closing(_connect(path)) as connection, connection:
                changed = connection.execute(
                    "UPDATE claims SET status = ?, note = ? WHERE claim_ref = ?",
                    (status, note, ref),
                ).rowcount
        except sqlite3.Error:
            raise ToolError("Failed to update claim") from None
        if not changed:
            raise ToolError("Unknown claim")
        return f"Claim {ref} is now {status}"

    return server


def main() -> None:
    """Run over stdio: ``server.py <workspace_root> [seed.json]``."""
    if len(sys.argv) < 2:
        print("Usage: python server.py <workspace_root> [seed.json]", file=sys.stderr)
        sys.exit(1)
    seed: dict[str, Any] | None = None
    if len(sys.argv) > 2:
        seed = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    create_finance_server(sys.argv[1], seed).run(transport="stdio")


if __name__ == "__main__":
    main()
