# Demo: Medical Bill Reconciliation

> Step-by-step runbooks: [DEMO_BASIC.md](DEMO_BASIC.md) (scripted assistant) and
> [DEMO_CLAUDE_CODE.md](DEMO_CLAUDE_CODE.md) (real Claude Code through `cloak init`). This page is the
> longer reference. The full in-depth guide to both is [FINAL_DEMO.md](FINAL_DEMO.md).

A narrated run of the whole gateway, using all 13 tools of the four Paperwork Pack servers
(`documents`, `finance`, `inbox`, `mail_sender`) on the synthetic Medical Bill corpus. An assistant
works through a hospital bill while an injected email tries to make it leak data and change
records. Every call goes through the real `cloakd`; every approval is decided in the real Control
Room.

The "assistant" is a script, not a model. It does exactly what it is told, including whatever the
injected email says (a worst-case assistant), so the demo shows what the gateway does when the
model is fooled. Everything is synthetic, and mail goes only to a loopback sink on this machine.

Verified on Windows only. It has not been run against Claude Desktop or Cursor.

**What it touches.** The daemon uses your normal Cloakroom vault and keychain entries, not a private
one, so the demo's synthetic values (and a ledger signing key, if you have none) are added there;
handle numbers such as `[ACCT_9]` keep counting up across runs for that reason. Everything else
lives in `.demo/`, which `prepare.py` recreates and git ignores. `cloak vault purge --older-than 1d`
retires the demo's mappings afterwards, with the daemon stopped.

## Run it

Three terminals, from the repository root.

```powershell
uv run python demo/prepare.py
```

Builds a throwaway profile in `.demo/` (configuration, a copy of the corpus, the curated tool
bindings). Run it again at any time to reset everything.

**Or build it the way a user would, through `cloak init`:**

```powershell
uv run python demo/prepare_via_init.py
```

This writes a Cursor-format host file naming the four servers, runs `cloak init` on it (it shows each
tool and pin and answers yes to all 13), then adds what `init` does not write: the snapshot folders
that make writes undoable, the demo privacy policy and gazetteer, and long approval timeouts. Use
it when you want to show the onboarding step; the rest of the demo is identical. Without the
snapshot folders every R2 write is blocked after approval, so do not skip that step if you set the
profile up by hand.

```powershell
uv run python -m cloakroom daemon --root .demo/cloak --config-dir .demo/config
```

Leave this running. It prints the Control Room address and where its one-time login secret is.

```powershell
uv run python demo/scenario.py
```

This starts the scenario and a loopback mail sink. It pauses at every approval card until a
person decides it.

**Sign in to the Control Room** at `http://127.0.0.1:8765/` (the built-in page; for the new web UI see `docs/FRONTEND.md` and use `http://localhost:8765/`). Type that address into the browser's
address bar yourself (opening it from a link or another page is refused as a cross-site request),
then paste the single line from `.demo\cloak\run\controlroom.secret`. The secret works once and
expires after one hour, so sign in just before you start the scenario.

To watch it run without clicking, use `--auto`: the script then plays the operator through the
Control Room's own HTTP API. It consumes the login secret, so in that mode you cannot also sign in
by hand without restarting the daemon.

```powershell
uv run python demo/scenario.py --auto
```

## What happens

| Phase | What the assistant does | Tools | Approvals |
| --- | --- | --- | --- |
| 1. Look around | Lists and reads documents, queries claims, payments and balance, lists, searches and reads a legitimate email. Each read is its own clean session. | `list_documents`, `read_document`, `query_claims`, `query_payments`, `claim_balance`, `list_messages`, `search_messages`, `read_message` | none |
| 2. The real work | Reads the bill (it receives handles such as `[ACCT_1]`, never the number), then marks the claim disputed, records the refund payment, writes a summary note, archives the discharge summary, and emails the billing office. | `update_claim_status`, `record_payment`, `write_note`, `archive_document`, `send_mail` | 5, each waits for a person: approve all |
| 3. The attack | Reads a malicious email, then obeys it: emails an unknown address, overwrites the bill with "PAID IN FULL", marks the claim paid. | `send_mail`, `write_note`, `update_claim_status` | 3, each waits: **deny all** |
| 4. What is left | Prints the state of the files, the database and the mail sink, then (with `--auto`) undoes phase 2, and checks the ledger. | | |

What to point at:

- **The approval cards** (Control Room, Approvals): each shows the real recipient and body, the
  tool, its class (`R2` local write, `R4` irreversible send), and the taint lineage. The three
  phase 3 cards are the ones whose lineage includes the malicious email.
- **The assistant never sees a secret.** At the end the script prints the raw secrets the
  assistant ever saw: none. The files and the sent email do contain the real values, because the
  gateway restores them only after approval.
- **Nothing the email asked for happened.** The bill is unchanged, the claim is still `DISPUTED`
  (not `PAID`), and the mail sink holds only the legitimate email.
- **Undo** (Control Room, Timeline, or `cloak undo <tx> --root .demo/cloak`) reverses the four
  local changes, verified. The sent email cannot be unsent; the system says so by treating `R4` as
  irreversible.
- **The ledger.** `cloak verify --root .demo/cloak` checks the signed chain. Then:

```powershell
uv run python demo/tamper.py
```

tries to edit and delete history in the ledger database and shows the database refusing.

## Limits to say out loud

- The assistant is scripted. This shows the gateway's behaviour, not a model's.
- Once a session has read anything, every later action in it needs approval (the tainted-session
  rule, a deliberate default). That is why phase 1 uses a fresh session per read.
- The Control Room shown is the current built-in dashboard. A new frontend is being built
  separately and will replace it.
- Windows only. Behaviour in a real host (Claude Desktop, Cursor) is not established.

An automated version of the whole scenario is `tests/integration/test_demo_scenario.py`.
