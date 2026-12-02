"""Try to rewrite and delete history in the demo ledger; the database must refuse."""

import sqlite3
from pathlib import Path

db = Path(__file__).resolve().parents[1] / ".demo" / "cloak" / "ledger.db"
db = db if db.exists() else next((db.parent).glob("*ledger*"), db)
with sqlite3.connect(db) as conn:
    for sql in ("UPDATE wal_entries SET status='COMMITTED'", "DELETE FROM wal_entries"):
        try:
            conn.execute(sql)
            print("!! accepted:", sql)
        except sqlite3.DatabaseError as error:
            print(f"refused: {sql}\n   -> {error}")
