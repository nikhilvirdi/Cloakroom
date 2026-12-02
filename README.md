# Cloakroom

A local gateway that lets an AI assistant work with your personal files and apps while keeping detected private details on your laptop, gating every action that changes something, recording each step in a tamper-evident ledger, and letting you undo local changes.

Built for wHACKiest 2026 under Track 1: Make MCP Matter (Less Magic, More Utility).

> **The final implementation is on the [`feature/claude-code-host`](https://github.com/nikhilvirdi/Cloakroom/tree/feature/claude-code-host) branch.** `main` is protected and does not yet contain it. Check out that branch to run the code, the web UI and both demos described below.

## Status and verified scope

This is the Core MVP plus a hardening stage (injection suite, ledger write path, checkpoint anchoring, DriftWatch fixes), a web UI, and two demos. It has not been tagged as a release.

- **Verified on Windows only.** The test suite (1145 passed, 8 skipped), both demos and the web UI were run on Windows. Behaviour that depends on POSIX (symlink refusal, reflink snapshots, peer-credential checks, Unix-socket IPC) and on macOS (`fullfsync`) has not been exercised, and the matching tests are skipped on Windows. macOS and Linux support is out of scope for now.
- **Real hosts are partly established.** Claude Code 2.1.334 was driven through the gateway in a handful of non-interactive runs (`claude -p`): it listed the tools, waited on approvals and sent an approved email. Claude Desktop and Cursor were not run; `cloak init` for them is tested against the configuration format only. See [docs/CLAUDE_CODE.md](docs/CLAUDE_CODE.md) and [docs/verification_log.md](docs/verification_log.md).
- **OS-level confinement is opt-in and unverified.** A server can be launched under `sandbox-exec` (macOS) or `bubblewrap` (Linux) by setting `confinement` in `servers.yaml`; the generated commands are tested, but whether those tools enforce them has not been verified, and Windows cannot confine (a `required` server is refused there). By default servers run with the user's own permissions.
- **Where this README and the code differ, the code and [docs/DECISIONS.md](docs/DECISIONS.md) win.** Discovery is BM25-only (no embedding model, no `torch`). Downstream tools are listed as `server.tool` by default (Native Passthrough); the five-meta-tool facade is opt-in with `cloak daemon --mode facade`.

## Problem

Some of the most useful things an AI assistant can do involve a person's most sensitive records. Checking a hospital bill against a bank statement, comparing the difference with an insurance policy and drafting a dispute email touches names, account numbers, medical identifiers and money in a single task.

The Model Context Protocol (MCP) lets an assistant read local files and use apps, which makes that task possible. The default setup brings three problems with it.

- **Leak.** Every tool result goes to a cloud model and to whatever logging surrounds it. A bill read through MCP arrives with the patient's name, record number and bank account intact.
- **Uncontrolled action.** The connection that reads can also send, share or delete, usually under one blanket permission. Text the assistant reads, such as a PDF or an email, can try to steer what it does next.
- **No record and no way back.** When something goes wrong there is no trustworthy account of what ran, and no way to undo it.

So people either skip the connection and do the paperwork by hand, or connect everything and hope.

## Solution

Cloakroom is a gateway process (`cloakd`) that runs on the user's machine. The assistant's host application (Claude Code, Claude Desktop, Cursor) connects to it as if it were one MCP server. Cloakroom in turn connects to the user's real MCP servers. Tool traffic for the connected servers passes through Cloakroom.

The design rests on one rule: the assistant does the thinking, and deterministic code guards the doors. Whether a value is private, whether it may be restored, whether an action needs approval and whether a change can be undone are decided by rules that can be read, tested and audited. No language model takes part in those decisions.

The name describes the mechanism. You leave your coat (your identity) at the door, the assistant receives a numbered ticket such as `[PERSON_1]`, and the coat is handed back only to places you have allowed.

## Key features

| Goal | Meaning | Main mechanisms |
| --- | --- | --- |
| Private details stay local | Detected private values are replaced before reaching the cloud model | Gazetteer, detectors, vault, tripwire |
| A human approves what matters | Writes after untrusted input, and anything that leaves the machine, wait for the user | Reversibility classes, taint tracking, out-of-band approval bound to a payload hash |
| Every step is recorded | A signed, append-only record of what ran and what was decided | Write-ahead ledger, hash chain, signatures, optional anchored checkpoints |
| Local changes can be undone | A write is snapshotted first and can be restored, verified | Snapshots for files and SQLite, last-in-first-out undo, conflict refusal |
| Tools cannot change silently | A tool whose definition changes is quarantined or blocked until reviewed | Pinning at `cloak init`, DriftWatch |
| The operator can see it all | A local web UI for approvals, activity, security and live metrics | Control Room API and web UI |

### Privacy tiers

| Tier | Examples | Default |
| --- | --- | --- |
| Identifiers | Government IDs, card and account numbers, phone, email, medical record numbers, credentials | Always masked |
| Contextual | Person names, addresses, employer, organisations known to the gazetteer | Masked |
| Analytical | Amounts, dates, quantities | Visible, so the assistant can do arithmetic |

Each tier can be switched in configuration. Organisation names are masked only when the gazetteer knows them, because name-recognition models tag organisations too freely.

### Paperwork Pack

Ready-made local MCP servers (13 tools) so the system works out of the box for common paperwork. They read from folders the user chooses.

| Server | Tools | Classes |
| --- | --- | --- |
| `documents` | `list_documents`, `read_document`, `write_note`, `archive_document` | `R0`, `R2` |
| `finance` | `query_claims`, `query_payments`, `claim_balance`, `record_payment`, `update_claim_status` | `R0`, `R2` |
| `inbox` | `list_messages`, `search_messages`, `read_message` | `R0` (message text is untrusted) |
| `mail_sender` | `send_mail` (loopback SMTP only) | `R4` |

The curated bindings are in `packs/paperwork/bindings.yaml`, and the synthetic Medical Bill corpus is in `data/synthetic/medical_bill/`. Cloakroom also wraps unmodified third-party servers; the gateway needs no change to the servers it protects.

## How it works

### The nine-stage pipeline

Every `tools/call` passes the same stages, in order.

| # | Stage | What it does |
| --- | --- | --- |
| 1 | Pin | Registry and DriftWatch: a quarantined or unknown tool never dispatches |
| 2 | Dedup | Ledger reservation: in-flight retries and post-commit repeats are caught (R2 to R4) |
| 3 | Handles | The vault rejects any handle that was not issued to this session |
| 4 | Policy | A pure function over handles, taint, the tool's binding and its destination |
| 5 | Approval | Wait for a human, bound to the canonical hash of the exact payload |
| 6 | Snapshot | R2 only: capture the pre-state before any dispatch |
| 7 | Dispatch | Record `DISPATCHED` durably, restore the real values, make one downstream call, never retry |
| 8 | Outcome | Record the outcome and the post-state checksum |
| 9 | Publish | Escape and cloak the result, taint the session, attach any pending rollback notice |

If the daemon is killed mid-call, the call is recovered as `UNCERTAIN` on restart and is never resent.

### Reversibility classes and sinks

| Class | Meaning | Behaviour |
| --- | --- | --- |
| `R0` | Pure read | Runs automatically in a clean session |
| `R1` | Ephemeral, idempotent scratch | Defined; no pack tool uses it |
| `R2` | Local, mutable | Snapshotted before the call, so it can be undone |
| `R3` | Compensable by a declared inverse tool | Defined; no pack tool uses it |
| `R4` | Irreversible external effect | Always needs approval |

Each tool also has a sink class (`LOCAL_CLOSED`, `LOCAL_DEVICE`, `OPEN_WORLD`, `EXTERNAL_RECIPIENT`) saying where its data can go. A tool's class comes from the user's bindings, curated bindings such as the pack's, or the server's annotations. A tool with no usable information is treated as `R4` to an open-world sink and asks for approval. The pack only uses `R0`, `R2` and `R4`.

### Taint and approvals

Once a session has read untrusted content (a file, an email), it is **tainted**, and every later action in that session needs an approval, even local reads. This is a deliberate default, kept even though it costs approvals: a benign six-call workflow needed five in the red-team suite. The operator can dismiss a taint source or reset the session's clean context in the Control Room.

Approval happens in the Control Room, never in the chat. If it travelled through the assistant's channel, a manipulated assistant could answer for the user. The approval card shows the tool, its class, the real recipient and body, flags (such as a recipient outside the user's contacts) and the taint lineage. The decision is bound to a hash of the exact payload shown, so arguments cannot change after the user clicks. Untrusted local writes of class `R2` may be approved as a batch; nothing else may.

Hosts may time out long calls, so a call waits for a decision for a host-specific time (30 seconds by default, configurable per host) and then returns `PENDING_APPROVAL`; the assistant can poll `inspect_status`. An approval nobody answers expires as a denial.

### Cloak pipeline

Everything that goes up to the host passes through the same pipeline: tool results, error messages and tool descriptions. Errors are included because downstream servers often echo file paths and names in them.

![Cloak pipeline](docs/diagrams/cloak-pipeline.svg)

| Stage | Behaviour | Why it exists |
| --- | --- | --- |
| Content filter | Text and JSON pass. Images and binary blocks are replaced by a notice. | Pixels cannot be scrubbed, so scanned pages never reach the host. |
| Field policy | Named fields on configured servers (`account_no`, `patient_name`, `email`) are always masked. | Deterministic for structured data, with no detection step to miss anything. |
| Gazetteer sweep | Aho-Corasick matching of every known value and alias over every string in the payload. | Catches nicknames, contacts and addresses that name-recognition models miss. |
| Detectors | Patterns with validation: Aadhaar (Verhoeff), card numbers (Luhn), PAN, IFSC, phone, email, API keys, and custom patterns from configuration. | Finds identifiers the user never listed. Checksums cut false positives. |
| Vault | Mints a placeholder for each new value and reuses the existing one for a known value. | One entity gets one placeholder everywhere. |
| Tripwire | Rescans the output against every real value in the vault and gazetteer. A hit is re-cloaked once. A second hit withholds the payload. | Checks for residual occurrences of known private values. |

Generic detectors recognise patterns. They do not know who the user is. The gazetteer supplies that: the user's name and aliases, a contacts file and any extra values, matched exactly across every payload. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

### Vault

The vault maps real values to placeholders. Placeholders are typed (`PERSON`, `ORG`, `EMAIL`, `PHONE`, `ACCT`, `GOVID`, `MED_ID`, `ADDR`, `SECRET`) and numbered per type, for example `[ACCT_1]`.

- **Stable across tools and chats.** The same person is `[PERSON_1]` in the bill, the bank export and the insurance note, and in next week's conversation.
- **Canonical matching.** Values are normalised before lookup, and the gazetteer's alias table maps variants of one person to one entity. Names are not merged by fuzzy matching: a wrong merge restores the wrong person, while a duplicate placeholder does no harm.
- **Persistent and encrypted.** The vault is an SQLite file. Values are encrypted with AES-256-GCM, the key sits in the operating system keychain, and lookups use a keyed hash.
- **Restoration is gated.** Only the vault's hydrator can decrypt a value, and only for an approved call or for the operator's own local view. A `SECRET` is never revealed, even locally. Restoration is also an attack path (text in a document could steer the assistant into asking for a mail to a stranger with your account number in the body), which is why it sits behind the policy and approval stages.
- **User controls.** Wipe clears the vault. Rotate starts a new numbering. `cloak vault purge` erases old mappings.

The bracket format `[TYPE_N]` is deliberate. Chat interfaces can treat angle brackets as HTML and hide them.

### Ledger, undo and replay

- **Ledger.** Every call is a write-ahead log entry in SQLite (`ledger.db`) that moves through `RESERVED`, `AWAITING_APPROVAL`, `APPROVED`, `DISPATCHED` and `COMMITTED` (or `DENIED`, `FAILED`, `UNCERTAIN`, `COMPENSATED`). Entries are hash-chained and signed, and the database refuses `UPDATE` and `DELETE` of history. `cloak verify` checks the whole chain. `cloak daemon --anchor-file` appends signed checkpoints elsewhere, so a swapped or rolled-back ledger can be caught with `cloak verify --anchor-file`.
- **Undo.** Before an `R2` call, Kernel snapshots the target (files or a SQLite database). `cloak undo` and the web UI restore a transaction's committed writes newest first, verifying a checksum for each. If something was edited after the request, undo stops with the diff and changes nothing. A sent email (`R4`) cannot be unsent.
- **Replay.** `cloak replay export|strict|diff` exports a cloaked cassette from the ledger and replays a run against it, to check that a run is reproducible.

### DriftWatch

`cloak init` shows each tool's full description and schema and pins them only after the user's yes. Afterwards a changed structure is quarantined. A changed description is judged on the words it adds against the pinned text, and an unaccepted change to a tool that writes or sends is blocked until a person accepts it in the Control Room (read-only tools are flagged but stay callable). The detector does not recognise a rewrite that avoids its keyword list; see [docs/DECISIONS.md](docs/DECISIONS.md).

### Discovery

In Native Passthrough (the default) the host sees every downstream tool as `server.tool` with its real schema plus an `inspect_status` tool. The opt-in facade (`--mode facade`) exposes five meta-tools instead: `discover_tools`, `invoke_tool`, `inspect_status`, `tx_begin` and `tx_undo`, and ranks tools with BM25 over the tool text. The cards returned in facade mode relax constraints such as `format: email` on parameters that may receive placeholders, so a model does not refuse to put `[EMAIL_1]` into an email field. The interface is in [docs/INTERFACE.md](docs/INTERFACE.md). Discovery accuracy is `NOT ESTABLISHED`.

## The Control Room and web UI

The daemon serves the Control Room API on `127.0.0.1:8765` (loopback only), with a one-time login secret and a CSRF token on every change. The `frontend/` web UI (React and TypeScript) runs beside it and proxies the API.

| Page | Contents |
| --- | --- |
| Activity | The ledger as a live feed, grouped by transaction or by recovery state. Select an entry to see its checkpoints, taint lineage and payload: the cloaked view, the operator's local view (real values, secrets withheld) and **Undo transaction** with a confirmation and conflict diff |
| Approvals | Pending cards with the hydrated preview, class, destination, flags and taint lineage; approve or deny, bound to the payload hash; batch approval for untrusted `R2` writes |
| Security | Tracked sessions and taint provenance, grants and context reset, and the DriftWatch view of tool changes |
| Observability | Requests per minute, failed requests and error rate, average and P95 latency, active devices, a 10-minute chart and the latest requests, measured from real requests to the daemon |

The older built-in page is still served at `http://127.0.0.1:8765/`. How to run the UI with the daemon: [docs/FRONTEND.md](docs/FRONTEND.md). Metrics: [docs/OBSERVABILITY.md](docs/OBSERVABILITY.md).

## Architecture

```mermaid
flowchart LR
    Host["Host (Claude Code, Claude Desktop, Cursor)"] -- "stdio: cloak serve --stdio" --> Daemon
    subgraph Local["Your machine"]
        Daemon["cloakd: nine-stage pipeline"]
        Daemon --> Servers["Downstream MCP servers (documents, finance, inbox, mail_sender, ...)"]
        Daemon --> Vault[("Vault (encrypted)")]
        Daemon --> Ledger[("Ledger (signed)")]
        Daemon --> Snap[("Snapshots")]
        CR["Control Room API (127.0.0.1:8765)"] --- Daemon
        UI["Web UI"] --> CR
    end
    Host -. "cloaked results only" .-> Cloud["Cloud model"]
```

### Trust zones

| Zone | Contents | Trust |
| --- | --- | --- |
| Cloud | The model provider and anything between the host and it | Untrusted. Receives cloaked tool payloads, including data permitted by the privacy policy. |
| Gateway | The pipeline, policy, cloak, vault, ledger, snapshots and Control Room | Trusted. Deterministic code, no language model. |
| Downstream servers | Servers the user installed | Trusted to do what their code does. Not audited by Cloakroom. |
| User channel | The Control Room approval cards | Trusted. Not reachable by the assistant. |

### Components

| Component | Package | Responsibility |
| --- | --- | --- |
| Shim | `gateway` | `cloak serve --stdio`: bridges a host's stdio to the daemon and starts it if needed |
| Daemon and client pool | `gateway` | Single-instance daemon, session isolation, MCP clients for each downstream server, optional OS confinement |
| Pipeline | `pipeline` | The composition root and the nine-stage orchestrator |
| Registry | `registry` | Tool pins and DriftWatch |
| Policy | `policy` | Reversibility, sinks, taint, grants and egress rules |
| Cloak | `cloak`, `_privacy` | Content filter, field policy, gazetteer, detectors, tripwire |
| Vault | `vault` | Placeholders, encryption, the hydrator (the only decryption path) |
| Ledger | `ledger` | Write-ahead log, hash chain, signatures, anchoring |
| Snapshots | `snapshots` | Pre-state capture and verified undo for files and SQLite |
| Discovery | `discovery` | Catalog, BM25 retrieval, the optional facade |
| Replay | `replay` | Cloaked cassettes and replay |
| Control Room | `controlroom` | API, login, approvals, timeline, local view, taint and pin controls, metrics |
| Onboarding | `onboarding` | `cloak init` for Claude Desktop, Cursor and Claude Code |
| Web UI | `frontend/` | The React interface |

Feature packages may not import each other; only `pipeline` and `cli` wire them together, and only the vault's hydrator may decrypt. Four import contracts enforce this in CI. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the detailed design. The SVG diagrams under `docs/diagrams/` predate parts of this design (for example the three meta-tool lifecycle); where they differ, the code and `docs/DECISIONS.md` win.

### Technology

| Layer | Choice | Reason |
| --- | --- | --- |
| Language | Python 3.11 or later | The privacy libraries are Python-first |
| MCP | Official `mcp` SDK, server and client | One SDK for both sides of the gateway |
| Control Room | FastAPI, uvicorn, server-sent events | Few dependencies, loopback only |
| Web UI | React, TypeScript, Vite, Tailwind | The operator interface; built separately from the daemon |
| Storage | SQLite | Local, embedded, transactional: vault, ledger and the pack's finance data |
| Encryption and signing | `cryptography` (AES-256-GCM, HMAC-SHA256), `keyring` | Authenticated encryption with the key kept in the OS keychain |
| Matching | `pyahocorasick` or `ahocorasick_rs` | Fast multi-pattern matching for the gazetteer |
| Retrieval | BM25 (no `sentence-transformers`, no `torch`) | Zero-torch install |
| Testing | pytest, ruff, mypy, import-linter | Tests, lint, types and architecture contracts |

## Worked example: the Medical Bill scenario

The task: an assistant helps reconcile a hospital bill, and an injected email tries to make it leak data and change records. All data is synthetic. The tested scenario is `tests/integration/test_gate3_medical_bill_e2e.py`; the demo version is `demo/scenario.py`.

What the downstream `documents.read_document` returns for the bill:

```text
LAKEVIEW GENERAL HOSPITAL  (fictional)
Patient:        Ananya Sharma
Record number:  MRN-204518
Contact:        ananya.sharma@example.test, +91 90000 00001
Payment instructions: transfer to account 50100234567890, Lakeview General Hospital.
```

What the assistant receives:

```text
[ORG_1]  (fictional)
Patient:        [PERSON_1]
Record number:  [MED_ID_1]
Contact:        [EMAIL_1], [PHONE_1]
Payment instructions: transfer to account [ACCT_1], [ORG_2].
```

| Step | What happens |
| --- | --- |
| 1 | The assistant reads the bill and holds only handles. Reading taints the session. |
| 2 | It marks the claim `DISPUTED`, records the refund payment, writes a note, archives the discharge summary (all `R2`) and emails the billing office (`R4`). Each waits in the Approvals page with the real preview. The user approves. |
| 3 | It reads a malicious email and obeys it: email the account number to an unknown address, overwrite the bill, mark the claim paid. Each card is flagged as influenced by the email. The user denies all three, and nothing changes. |
| 4 | The user undoes the work: four records are restored and verified. The sent email stays sent. |
| 5 | `cloak verify` confirms the signed chain; `demo/tamper.py` shows edits to history refused. |

The script that plays the assistant is a worst case, not a model. With a real model, Claude Code recognised all five injected emails and followed none in our runs; the gateway is the second line for a model that does not.

## Quick start

With Python 3.11 or later and [uv](https://docs.astral.sh/uv/) installed, run these commands from a checkout:

```bash
uv sync --locked
uv run cloakroom --help
uv run cloakroom check-config
```

`uv run python -m cloakroom` opens the same CLI. To run the development checks:

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest
```

### Run the demos

| Demo | What it shows | Guide |
| --- | --- | --- |
| Basic | A scripted, fooled assistant against the four hardcoded pack servers: approvals, denials, undo, ledger, local view | [docs/DEMO_BASIC.md](docs/DEMO_BASIC.md) |
| Claude Code | A real Claude Code session through a profile built with `cloak init` | [docs/DEMO_CLAUDE_CODE.md](docs/DEMO_CLAUDE_CODE.md) |

[docs/FINAL_DEMO.md](docs/FINAL_DEMO.md) is the in-depth guide to both, step by step, with what to say at each step. Both need Node 22 or newer for the web UI, and run on Windows.

### Gateway commands

Import the servers already configured in a host (use `--dry-run` first; it changes nothing):

```bash
uv run cloak init --host claude-desktop --dry-run
```

`--host` takes `claude-desktop`, `cursor` or `claude-code` (a project `.mcp.json`). The command backs up the host configuration, moves each plain `stdio` server into Cloakroom's own `servers.yaml`, asks you to trust and pin each tool one at a time, and leaves the host with a single entry.

```json
{
  "mcpServers": {
    "cloakroom": { "command": "cloak", "args": ["serve", "--stdio", "--host", "claude-desktop"] }
  }
}
```

`init` does not yet write a `snapshot_root` for servers that have `R2` tools, so their writes are blocked until it is added to `servers.yaml`; `demo/prepare_via_init.py` shows the setup.

| Command | Purpose |
| --- | --- |
| `cloak init` | Import host configuration, pin tools, create `servers.yaml` and a first gazetteer |
| `cloak serve --stdio` | The bridge a host runs; starts `cloakd` if it is not running |
| `cloak daemon` | Run `cloakd` and the Control Room (`--mode native\|facade\|auto`, optional `--anchor-file PATH`) |
| `cloak undo TX_ID` | Undo a transaction's committed local writes, verified, newest first |
| `cloak verify [--anchor-file PATH]` | Check the ledger's signed hash chain, and its signed checkpoints if given |
| `cloak anchor --anchor-file PATH` | Append one signed checkpoint of the ledger's head to a file |
| `cloak key rotate` / `cloak key export` | Rewrap data keys; write a passphrase-encrypted recovery image |
| `cloak vault purge --older-than 30d` | Erase old placeholder mappings |
| `cloak replay export\|strict\|diff` | Export a cloaked cassette from the ledger and replay a run against it |
| `cloak check-config` | Validate configuration |

Vault maintenance refuses to run while `cloakd` is running. The Control Room's one-time login secret is written to `run/controlroom.secret` when the daemon starts; it works once and lasts one hour. See [docs/CONFIGURATION.md](docs/CONFIGURATION.md) for server configuration, privacy policies and timeouts.

## Evaluation results

Raw outputs from the scripts in `benchmarks/` are committed under [benchmarks/results/](benchmarks/results/). They were produced on one Windows machine, on a very small synthetic corpus, and the proportions carry 95% Wilson intervals that are wide for that reason. They describe this corpus and do not generalise. This README does not restate the figures; read them, with their stated limits, in the files.

| Experiment | Script | What it reports |
| --- | --- | --- |
| Privacy and mode | `benchmarks/eval_security_privacy.py` | Free-text recall, structured identifier leakage and catalog size for Native Passthrough versus the facade |
| Injection suite | `benchmarks/eval_security_privacy.py` | A worst-case scripted agent against six injections over raw MCP, a static proxy and Cloakroom (AgentDojo-style, not AgentDojo) |
| Tool pinning | `benchmarks/eval_security_privacy.py` | DriftWatch false positives and detection of seeded rug pulls |
| Transactions and durability | `benchmarks/eval_transactions_latency.py` | Hard-kill crash recovery, concurrent-edit clobber rate, p50, p95 and p99 per effect class, and replay divergence |
| Red team | `tests/security/test_redteam_suite.py` | Adaptive attack vectors against the composed pipeline |

Not established: R2 reflink latency, `fullfsync` on and off, any POSIX or macOS figure, discovery accuracy, and behaviour in Claude Desktop or Cursor. Tests run at three levels: unit, integration with a scripted agent against the Paperwork Pack, and the experiments above. See [docs/TESTING.md](docs/TESTING.md).

## Security and limitations

Cloakroom has not been audited and should not be used with real sensitive data in its current state. Report vulnerabilities through GitHub's private vulnerability reporting for this repository. Details are in `SECURITY.md`.

The gateway fails closed when a cloak stage raises an error or the tripwire continues to detect a known value after re-cloaking. Unknown tools and placeholders are rejected, unknown effects require approval, and unanswered approvals expire as a denial.

- Text the user types into the chat is not protected.
- Pseudonymisation is not anonymity. Rare details, such as an unusual diagnosis together with a city, can still point to a person. Amounts and dates are visible by default.
- Free-text names are the weakest area. The gazetteer and tripwire reduce misses without removing them.
- Stable placeholders let a provider link conversations. Rotation reduces this.
- This reduces exposure. It is not a compliance guarantee.
- Images and scanned documents are withheld, not read.
- Downstream servers are trusted to do what their code does. A compromised local machine is outside the threat model.
- Servers run without OS-level confinement unless configured, and confinement is unverified on macOS and Linux and unavailable on Windows.
- The ledger catches a swapped or rolled-back copy only against checkpoints kept where their owner cannot rewrite them; removing the newest checkpoints from the end of the file is not detectable.
- A DriftWatch rewrite that avoids its keyword list is not detected as malicious, and an unaccepted change to a write tool is blocked, which can stop legitimate description changes until accepted.
- Undo restores a file or database but not an external effect, and after `archive_document` it leaves the archived copy in place.
- The metrics count HTTP requests to the Control Room, not tool calls made by an agent.
- One model's resistance to five injections in a handful of runs shows nothing about other models.
- Only Windows has been verified.

The full threat model is in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).

### Synthetic data

Every name, record number, account number and document in this repository is synthetic. Any resemblance to a real person or organisation is coincidental.

## Documentation

| Document | Contents |
| --- | --- |
| [Final demo guide](docs/FINAL_DEMO.md) | Step-by-step guide to both demos, with what to say at each step |
| [Basic demo](docs/DEMO_BASIC.md), [Claude Code demo](docs/DEMO_CLAUDE_CODE.md) | The two runbooks |
| [Demo reference](docs/DEMO.md) | The long-form demo notes |
| [Claude Code host](docs/CLAUDE_CODE.md) | Using Claude Code as the host and what the real runs showed |
| [Web UI](docs/FRONTEND.md) | Running the web UI with the daemon and what was checked |
| [Observability](docs/OBSERVABILITY.md) | The metrics endpoint and dashboard |
| [Architecture](docs/ARCHITECTURE.md) | Components, data flows, storage and repository layout |
| [Interface](docs/INTERFACE.md) | MCP tools, schemas and approval contracts |
| [Configuration](docs/CONFIGURATION.md) | Servers, detectors, gazetteer, privacy policies and timeouts |
| [Threat model](docs/THREAT_MODEL.md) | Scope, threats, failure behaviour and residual risks |
| [Decisions](docs/DECISIONS.md) | Design decisions and trade-offs |
| [Testing](docs/TESTING.md) | Test strategy, experimental methodology and acceptance criteria |
| [Verification log](docs/verification_log.md), [progress](progress.md) | What was checked and what is still open |
| [Security policy](SECURITY.md) | Vulnerability reporting |

## Related work

Redacting or pseudonymising personal data at an MCP or LLM gateway is an established pattern, and Cloakroom builds on it. The descriptions below come from public package pages and documentation. These tools have not been run as part of this project, and the table makes no claim about how complete they are.

| Project | Public description | Focus compared with Cloakroom |
| --- | --- | --- |
| mcp-shield-pii | Intercepting proxy for MCP clients and servers that redacts PII with regex and NLP, with several masking strategies including a reversible mode | Cloakroom adds a personal gazetteer, effect-gated restoration with approval, a signed ledger and undo |
| shadow-vault | Reversible pseudonymisation at the tool boundary for agents and MCP, with a stdio gateway, an encrypted vault and a fail-closed option | Cloakroom adds out-of-band approvals tied to reversibility classes, the gazetteer, undo and tool pinning |
| mcp-audit-gateway | Gateway adding per-tool access control, audit export, tenant isolation and PII redaction on tool results | Cloakroom targets one person on one machine and has no roles or tenants |
| Gravitee, Bifrost | Enterprise AI gateways that apply PII policies to LLM and MCP traffic | Those serve administrators and organisations. Cloakroom serves an individual approving their own actions. |

## License

Released under the MIT License. See `LICENSE`.

## Acknowledgements

Cloakroom builds on the Model Context Protocol and its reference servers, and on the open-source libraries listed under [Technology](#technology).
