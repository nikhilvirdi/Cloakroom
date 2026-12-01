# Dev B Task Status

**Developer:** Dev B  
**Track:** Durability, Runtime, Control Room & Harness

## Current Tasks

### Stage 1: Core Foundations

#### B-01: Append-Only WAL Ledger
**Status:** MERGED  
**Branch:** feature/dev-b/b01-wal-ledger  
**Description:** Implement signed ledger with crash recovery

#### B-02: Documents Server & Scripted Host
**Status:** MERGED  
**Branch:** feature/dev-b/b02-documents-scripted-host  
**Description:** Implement reference MCP server and test harness

### Stage 2: Snapshots & Daemon

#### B-03: Snapshots & LIFO Undo
**Status:** PR READY  
**Branch:** feature/dev-b/b03-snapshots-undo  
**Description:** Implement snapshot capture and rollback

#### B-04: cloakd Gateway & Protocol
**Status:** UNIT TESTED  
**Branch:** feature/dev-b/b04-daemon-shim-gateway  
**Description:** Implement daemon gateway with stdio shim

### Stage 3: Control Room & Pack

#### B-05: Hardened Control Room
**Status:** PR READY  
**Branch:** feature/dev-b/b05-control-room  
**Description:** Implement FastAPI control room with SSE

Notes for the integration owner (C-03):
- Contract change approved by the coordinator: `LedgerPort.recent_entries` (separate commit, recorded in `docs/DECISIONS.md`).
- Wiring needed from `pipeline/` (Dev C): pass `ControlRoomApprovals` as the `ApprovalResolver`; supply `TaintControl`, `PinSource`, `CardContextSource`, `Decloaker` (never called for SECRET handles), and `RollbackNotifier` (the pipeline needs a public way to queue a rollback notice for a session). Call `build_control_room(...)` from cloakd with a secret path under the run dir.
- Bootstrap secret: owner-only file, single use, 10 minute expiry, destroyed after 5 wrong guesses. Default listen address 127.0.0.1:8765 (loopback only).
- Static assets live in `src/cloakroom/controlroom/static/`; packaging must include them. The React app in `frontend/` is untouched and unwired.
- Verified on Windows, including a live browser pass over all four views.

#### B-06: Pack Servers & Init Wizard
**Status:** PR READY  
**Branch:** feature/dev-b/b06-paperwork-pack-init (stacked on b05)  
**Description:** Implement paperwork pack and onboarding

Notes for the integration owner (C-03):
- Decisions taken with the coordinator: `cloak init` leaves ONE `cloakroom` gateway entry in the host config (not one wrapper per server); env values move to the OS keychain under `cloakroom.server.<id>` (the service the gateway reads) and only the variable names go to a sidecar `server_credentials.yaml`; first-pin hashing is an injected `PinHasher`.
- Wiring needed: `cloak init` in `cli.py` (Dev C) constructing `InitWizard` with `ConsoleIO`, `KeychainSecretStore`, a `ToolLister` built on the gateway client pool, and a registry-backed `PinHasher`; C-03 should turn `server_credentials.yaml` into `ServerSpec.credentials`.
- Finding: the registry raises for a server that has no entry in `tool_bindings.yaml`, which would block it outright instead of treating its tools as unbound (R4, approval). The wizard therefore writes an entry for every server, even with no tools. Dev A may want an explicit unbound-server default.
- Finance write tools take the database file name as a required, checked `database` argument so the binding selector `$.database` has something to snapshot. `documents.archive_document` undo restores the source path but leaves the archived copy (one target per call).
- `.importlinter` does not list `onboarding` in the sibling-independence contract yet (Dev C file); the package imports only ports, errors, and configuration.
- The plan text says to wrap each server entry; DECISIONS.md says one gateway entry. Followed DECISIONS.md, confirmed with the coordinator.
- Mail sender talks only to a loopback SMTP sink (Mailpit default 127.0.0.1:1025); tests use an in-test asyncio sink, so no new dependency.

### Stage 4: Replay & Evaluation

#### B-07: Cassette Replay & Latency Eval
**Status:** PR READY
**Branch:** `feature/dev-b/b07-cassette-replay-benchmarks` (base `integration@75f573a`; A-06 not merged, no file overlap)
**Description:** Cloaked cassette export, Strict/Diff virtual server, durability and latency benchmark

**Completed Work:**
- `src/cloakroom/replay/cassette.py`, `exporter.py`, `virtual_server.py`: portable JSON cassette; export refuses (`CassetteLeakError`, findings name where and what kind, never the value) if any injected scanner flags an argument, result or schema; Strict Replay halts at the exact `first_divergence_index` with an argument diff; Diff Mode returns `NO_RECORDED_RESPONSE` for unseen calls and reports unseen-call rate, policy-violation delta and measured wall-clock runtime.
- `tests/unit/test_replay.py`: 29 tests, including `first_divergence_index` at every position and zero seeded identifiers in the exported cassette (checked independently of the scanners).
- `benchmarks/eval_transactions_latency.py`: crash recovery with a real hard kill of a child process, concurrent-edit clobber rate, p50/p95/p99 per class, and replay-divergence correctness. JSON or CSV to stdout or `--out`; refuses to write under `benchmarks/results/`.

**Definitions and limits (read before quoting anything)**
- "Policy violation" is defined only from a recording: a call whose recorded outcome was `DENIED`. Baseline = `DENIED` entries in the cassette; delta = replayed minus baseline. Unseen calls are reported separately and never judged.
- The scanners are injected. Defaults are known protected strings, email shapes and digit runs of 9 or more. A scanner built on the cloak engine's tripwire or gazetteer can be passed in by the composition root; this package imports no feature package. That adapter is not written.
- The virtual server compares *cloaked* arguments. Mapping a live pipeline's hydrated arguments back to cloaked ones (so a live agent can be replayed through `compose_pipeline`) is a wiring decision for Dev C at C-04, and `cloak replay` is not wired into the CLI.
- Benchmark figures are Windows only. R2 reflink and `fullfsync` ON/OFF are `NOT ESTABLISHED` (no reflink here; `PRAGMA fullfsync` is macOS-only). `synchronous=FULL` is the ledger's real setting. `--sync-contrast` adds a labelled non-production `synchronous=OFF` run.
- The benchmark overrides the ledger's private `_PRAGMAS` tuple at run time to compare settings; it changes no source.
- Crash recovery uses a Windows-only shared keychain between processes; other platforms report `NOT ESTABLISHED`.
- Sample sizes are small and the wide Wilson intervals say so. No latency number is a budget or a claim.

### Stage 5: Post-MVP

#### B-08: Write-Path Optimization
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Optimize write performance

#### B-09: OS Confinement & Anchoring
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Implement OS-level confinement

#### B-10: Control Room UI Polish
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Polish control room interface

---

**Last Updated:** [Date of C-00 integration]
