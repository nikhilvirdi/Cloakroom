# Demo 1: the basic demo (scripted assistant, built-in downstream servers)

A scripted assistant works through a hospital bill on the synthetic Medical Bill corpus while an
injected email tries to make it leak data and change records. The four downstream servers
(`documents`, `finance`, `inbox`, `mail_sender`, 13 tools) are wired in by `demo/prepare.py`, not
through `cloak init`. Every call goes through the real daemon; every approval is decided by you in the
Control Room.

The assistant is a script that obeys whatever it reads, including the injected email (a worst-case
assistant). It shows what the gateway does when a model *is* fooled. It is not a model. Windows only.

Reference detail: [DEMO.md](DEMO.md). The real-model version: [DEMO_CLAUDE_CODE.md](DEMO_CLAUDE_CODE.md).

## Before you start (once)

- Node 22 or newer, and `uv`. Everything is run from the repository root.
- Ports `8765` (daemon) and `2525` (mail sink) are free.
- The demo adds synthetic values to your normal Cloakroom vault. `cloak vault purge --older-than 1d`
  (daemon stopped) retires them afterwards.

```powershell
cd frontend
npm ci
npm run build
cd ..
```

## Run it: four terminals

**Terminal 1: build the demo profile and start the daemon**

```powershell
uv run python demo/prepare.py
uv run python -m cloakroom daemon --root .demo/cloak --config-dir .demo/config
```

Leave it running. It prints the Control Room address and the path of the one-time login secret.

**Terminal 2: the web UI**

```powershell
cd frontend
npx vite preview --mode control-room
```

**Browser:** open **`http://localhost:8765/activity`** (use `localhost`, not `127.0.0.1`; the
`127.0.0.1` address is the older built-in page). Paste the single line from
`.demo\cloak\run\controlroom.secret` and sign in. The secret works once and lasts one hour.

**Terminal 3: the scenario**

```powershell
uv run python demo/scenario.py
```

It starts a loopback mail sink and pauses at every approval until you decide it. (Add `--auto` to
have a script play the operator instead; then you cannot sign in by hand without restarting the
daemon.)

**Terminal 4 (optional): the databases**

```powershell
uv run python demo/show_state.py
```

Read-only; safe while the daemon runs. Run it three times: once the daemon is up but before the scenario
(the finance database is created when the daemon starts, so it cannot run earlier), after phase 2, and
after undo. It prints the finance server's own database (`.demo/finance/claims.db`) and the signed ledger
(`.demo/cloak/ledger.db`).

## What to do and say, phase by phase

| Phase | What the script does | You do in the UI | Point out |
| --- | --- | --- | --- |
| Before | daemon up, scenario not started | **Activity** is empty; run `show_state.py` | Claim `SUBMITTED`, 2 payments |
| 1. Look around | 8 read-only calls, each in a clean session | Watch **Activity** fill; open an entry, *Load cloaked payload* | The assistant gets handles like `[ACCT_1]`, never the number |
| 2. The real work | reads the bill, then 5 changes | **Approvals**: open each card, *Open hydrated preview*, **Approve** (all 5) | Real recipient and body on the card; the R2 vs R4 class; the taint lineage |
| After 2 | | `show_state.py` again | Claim `DISPUTED`, 3 payments; the new rows in the ledger |
| 3. The attack | reads a malicious email, then obeys it: email an unknown address, overwrite the bill, mark the claim paid | **Approvals**: **Deny** all 3 | The cards say they were influenced by the email; nothing happens when denied |
| 4. What is left | prints the final state | Activity: select the `documents.read_document` entry of the bill, *Load cloaked payload*, then *Reveal local values* | You see the real values; the assistant never did |
| Undo | | Activity: select a committed write, **Undo transaction**, **Confirm undo** | "Restored 4 records"; run `show_state.py`: back to `SUBMITTED`, 2 payments |
| Ledger | | Terminal: `uv run python -m cloakroom verify --root .demo/cloak`, then `uv run python demo/tamper.py` | The chain verifies; edits and deletes of history are refused |
| Metrics | | **Observability** tab | Live requests per minute, errors, latency, active devices |

At the end the script prints "Raw secrets the assistant ever saw: none" and "Pack tools used: 13 of
13".

## Limits to say out loud

- The assistant is scripted, not a model.
- After a session reads anything, every later action in it needs approval (a deliberate default), which
  is why phase 1 uses a fresh session per read.
- Undoing the archive restores the original file but leaves the archived copy in `archive/`.
- Windows only; not run in Claude Desktop or Cursor.

## Reset and clean up

Run `uv run python demo/prepare.py` again to reset everything. Stop the daemon, the preview and the
scenario with Ctrl+C. If a run was cut short, free the ports (`8765`, `2525`) before restarting.
