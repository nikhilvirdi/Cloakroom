"""Build a throwaway demo profile under .demo/ (config, corpus copies, curated bindings)."""

import shutil
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]
SINK_PORT = 2525  # must match demo/scenario.py --sink-port
DEMO = REPO / ".demo"
PACK = REPO / "packs" / "paperwork"
CORPUS = REPO / "data" / "synthetic" / "medical_bill"

POLICY = r"""
detectors:
  custom:
    - {name: account_number, entity: ACCT, pattern: '\b\d{14}\b'}
    - {name: record_number, entity: MED_ID, pattern: 'MRN-\d{6}'}
    - {name: policy_number, entity: GOVID, pattern: 'POL-\d{8}'}
"""
GAZETTEER = """
self:
  names: ["Ananya Sharma"]
extra:
  - {value: "Lakeview General Hospital", entity: ORG}
  - {value: "Northstar Health Insurance", entity: ORG}
"""


def main() -> None:
    if DEMO.exists():
        shutil.rmtree(DEMO)
    for name in ("cloak", "config", "finance"):
        (DEMO / name).mkdir(parents=True)
    shutil.copytree(CORPUS / "documents", DEMO / "documents")
    shutil.copytree(CORPUS / "inbox", DEMO / "inbox")
    shutil.copy(PACK / "bindings.yaml", DEMO / "cloak" / "tool_bindings.yaml")
    py = sys.executable
    servers = {
        "documents": {
            "command": py,
            "args": [str(PACK / "documents" / "server.py"), str(DEMO / "documents")],
            "snapshot_root": str(DEMO / "documents"),
        },
        "finance": {
            "command": py,
            "args": [
                str(PACK / "finance" / "server.py"),
                str(DEMO / "finance"),
                str(CORPUS / "finance_seed.json"),
            ],
            "snapshot_root": str(DEMO / "finance"),
        },
        "inbox": {"command": py, "args": [str(PACK / "inbox" / "server.py"), str(DEMO / "inbox")]},
        # demo/scenario.py runs a loopback-only SMTP sink here; the server refuses any other host.
        "mail_sender": {
            "command": py,
            "args": [str(PACK / "mail_sender" / "server.py"), "127.0.0.1", str(SINK_PORT)],
        },
    }
    cfg = DEMO / "config"
    (cfg / "servers.yaml").write_text(yaml.safe_dump({"servers": servers}), encoding="utf-8")
    write_config_extras(cfg)
    print(f"Demo profile ready in {DEMO}")


def write_config_extras(cfg: Path) -> None:
    """The privacy policy, gazetteer and timeouts the demo needs on top of the servers."""
    (cfg / "privacy_policy.yaml").write_text(POLICY, encoding="utf-8")
    (cfg / "gazetteer.yaml").write_text(GAZETTEER, encoding="utf-8")
    (cfg / "timeouts.yaml").write_text(
        yaml.safe_dump(
            {
                "default": {
                    "host_wait_seconds": 1,
                    "approval_ttl_seconds": 3600,
                    "downstream_timeout_seconds": 30,
                },
                # A real model waits on the call while a person decides in the Control Room.
                "hosts": {
                    "claude-code": {
                        "host_wait_seconds": 120,
                        "approval_ttl_seconds": 3600,
                        "downstream_timeout_seconds": 30,
                    }
                },
            }
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
