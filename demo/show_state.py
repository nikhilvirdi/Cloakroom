"""Print the demo's two SQLite databases, read-only: the finance data and the signed ledger.

Safe to run while the daemon is up. usage: ``uv run python demo/show_state.py [demo-dir]``
"""

import sqlite3
import sys
from pathlib import Path

demo = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / ".demo")


def rows(path: Path, query: str) -> list[tuple[object, ...]]:
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as connection:
        return connection.execute(query).fetchall()


finance = demo / "finance" / "claims.db"
ledger = demo / "cloak" / "ledger.db"

print(f"== {finance}  (the finance server's own database)")
for row in rows(finance, "SELECT claim_ref, status, note FROM claims"):
    print("  claim  ", row)
for row in rows(finance, "SELECT * FROM payments"):
    print("  payment", row)

if not ledger.exists():
    sys.exit("\nNo ledger yet: start the daemon and run the scenario first.")
print(f"\n== {ledger}  (Cloakroom's signed, append-only ledger; newest first)")
for seq, tool, r_class, status in rows(
    ledger,
    "SELECT seq_no, tool_id, reversibility_class, status FROM wal_entries "
    "ORDER BY seq_no DESC LIMIT 15",
):
    print(f"  #{seq:<4} {tool:<30} {r_class:<3} {status}")
(count,) = rows(ledger, "SELECT COUNT(*) FROM wal_entries")[0]
print(f"  ({count} ledger rows in total; each is hash-chained and signed. Check: cloak verify)")
