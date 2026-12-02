"""Build the demo profile the way a user would: through ``cloak init``.

A host (Cursor format here) lists the four Paperwork Pack servers. ``cloak init`` moves them behind
Cloakroom, shows each tool and pins it (this script answers yes to every pin, as a person would after
reading them), and writes ``servers.yaml``, the lock file and the bindings. Then the three things
``init`` does not write are added: the snapshot folders that make writes undoable, the demo's privacy
policy and gazetteer, and long approval timeouts. Everything lands in ``.demo/``, as with
``prepare.py``, so ``demo/scenario.py`` and ``cloak daemon`` run on it unchanged.

The host configuration is a copy in ``.demo/host.json``; no real Claude Desktop or Cursor file is read.
"""

import json
import shutil
import subprocess
import sys

import prepare
import yaml

DEMO = prepare.DEMO
PACK = prepare.PACK
CORPUS = prepare.CORPUS


def main() -> int:
    if DEMO.exists():
        shutil.rmtree(DEMO)
    for name in ("cloak", "config", "finance"):
        (DEMO / name).mkdir(parents=True)
    shutil.copytree(CORPUS / "documents", DEMO / "documents")
    shutil.copytree(CORPUS / "inbox", DEMO / "inbox")
    py = sys.executable
    host = {
        "mcpServers": {
            "documents": {
                "command": py,
                "args": [str(PACK / "documents" / "server.py"), str(DEMO / "documents")],
            },
            "finance": {
                "command": py,
                "args": [
                    str(PACK / "finance" / "server.py"),
                    str(DEMO / "finance"),
                    str(CORPUS / "finance_seed.json"),
                ],
            },
            "inbox": {
                "command": py,
                "args": [str(PACK / "inbox" / "server.py"), str(DEMO / "inbox")],
            },
            "mail_sender": {
                "command": py,
                "args": [
                    str(PACK / "mail_sender" / "server.py"),
                    "127.0.0.1",
                    str(prepare.SINK_PORT),
                ],
            },
        }
    }
    (DEMO / "host.json").write_text(json.dumps(host, indent=2), encoding="utf-8")
    command = [
        py,
        "-m",
        "cloakroom",
        "init",
        "--host",
        "cursor",
        "--host-config",
        str(DEMO / "host.json"),
        "--config-dir",
        str(DEMO / "config"),
        "--curated-bindings",
        str(PACK / "bindings.yaml"),
        "--root",
        str(DEMO / "cloak"),
    ]
    print("Running: cloak init (answering yes to each pin)\n")
    result = subprocess.run(command, input="y\n" * 64, text=True, check=False)
    if result.returncode != 0:
        print("\ncloak init failed; the profile is incomplete.", file=sys.stderr)
        return result.returncode

    servers_file = DEMO / "config" / "servers.yaml"
    document = yaml.safe_load(servers_file.read_text(encoding="utf-8"))
    document["servers"]["documents"]["snapshot_root"] = str(DEMO / "documents")
    document["servers"]["finance"]["snapshot_root"] = str(DEMO / "finance")
    servers_file.write_text(yaml.safe_dump(document), encoding="utf-8")
    prepare.write_config_extras(DEMO / "config")
    # For Claude Code: the one entry a host would hold after init, as a file to pass to --mcp-config.
    claude_code = {
        "mcpServers": {
            "cloakroom": {
                "type": "stdio",
                "command": py,
                "args": [
                    "-m",
                    "cloakroom",
                    "serve",
                    "--stdio",
                    "--host",
                    "claude-code",
                    "--root",
                    str(DEMO / "cloak"),
                ],
            }
        }
    }
    (DEMO / "claude-code.mcp.json").write_text(json.dumps(claude_code, indent=2), encoding="utf-8")
    print(f"\nDemo profile ready in {DEMO} (built with cloak init)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
