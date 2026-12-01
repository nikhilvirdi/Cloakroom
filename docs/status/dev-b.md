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

#### B-08: Profile-Driven Ledger Write-Path Optimization
**Status:** DONE ON `feature/stage5-hardening` (not yet merged)
**Description:** Profile the ledger's per-call cost and remove the connection overhead, keeping every commit durable

**Profile first (Windows, `synchronous=FULL`, per call).** One call makes 8 to 13 ledger transactions, 5 or 6 of them writes. With one connection per transaction the ledger cost about 54 to 83 ms of a 149 to 172 ms call, split into setup 22 to 39 ms (a fresh connection's first file touch is about 2 to 3 ms), body 5 to 13 ms and commit-plus-close 28 to 37 ms. Total fsync is only about 24 to 28 ms (a `synchronous=OFF` diagnostic run), and the three non-critical fsyncs could save under 14 ms, so relaxing fsync was not the best lever.

**Change (user-approved: connection reuse, opt-in).**
- `LedgerStore(..., reuse_connection=True)` keeps one connection for its lifetime behind a lock; `close()` releases it. `compose_pipeline` turns it on and registers `close` on its exit stack. A plain `LedgerStore()` is unchanged (one connection per transaction), so the CLI, replay and tests behave as before.
- **No durability change.** Every commit still uses `synchronous=FULL`, including `DISPATCHED`; a test asserts the reused connection reports `synchronous=FULL` and `journal_mode=wal`. No transaction was merged or split, so the pre-dispatch `DISPATCHED` fsync invariant is untouched. No port changed.

**Measured result (same 30-call sequence, in-repo `--ledger-profile`).** Ledger cost per call falls to about 11 to 16 ms (setup 3.5 to 6 ms, commit 5 ms). Median call time: R0 149 to 108 ms, R2 172 to 115 ms, R4 171 to 106 ms (28 to 38% lower). Controlled 100-call comparisons, two rounds each, agree: R0 p50 182/186 to 143/136 ms, R2 233/234 to 161/164 ms, R4 258/257 to 200/185 ms; p95 improved or held.

**Crash recovery, parity checked.** The test file now runs every ledger test in both modes (75 tests pass); the Gate 1 to 3 end-to-end tests pass, including the crash scenario; and the benchmark's real hard kill of a child process recovered 5 of 5 as `UNCERTAIN` with a verifying chain and nothing resent, the same as before.

**One regression found and fixed on the way.** With a reused connection a killed process leaves its `-wal` and `-shm` behind (the old design deleted them on every close), and on Windows the first open right afterwards failed for under half a second with `disk I/O error`. `get_connection` now retries only that error, for at most 4 s, closing each failed attempt; any other error is raised at once. Covered by three unit tests.

**Not established / limits.**
- Benchmark latency is noisy on this machine. One full benchmark run after the change gave R4 p50 405 ms (p95 631 ms), worse than before, while the same run's R0 and R2 improved and four other runs of R4 (isolated or controlled) gave 176 to 213 ms. I could not reproduce the 405 ms run and have not found its cause; treat single-run R4 figures with caution.
- Crash testing here is a process kill. A power loss or OS crash is not exercised, though no commit was made less durable.
- Windows only.

#### B-09: OS Confinement & External Checkpoint Anchoring
**Status:** DONE ON `feature/stage5-hardening` (not yet merged); macOS and Linux enforcement NOT ESTABLISHED
**Description:** Opt-in OS confinement of downstream servers, and signed ledger checkpoints kept outside the ledger

**Decisions (user-approved).** Confinement is generators plus fail-closed: pure functions build the macOS `sandbox-exec` profile and the Linux `bwrap` command, tested on any OS; a server is spawned confined only on macOS or Linux; it is off by default and opt-in per server; `required` on a platform that cannot confine (Windows) refuses to start the server and never runs it unconfined. Anchoring targets an append-only file path (works on Windows with no extra tools); git is not used.

**Confinement (`gateway/confinement.py`, `gateway/client_pool.py`).**
- Linux: `bwrap` starts from an empty filesystem and gains only the listed roots; `--unshare-all` (no network unless `network: host`), `--die-with-parent`, `--new-session`, and a cleared environment rebuilt from the pool's allowlist, so `~/.cloak`, the daemon's socket and a secret-service address are not reachable.
- macOS: a `(deny default)` profile with allowances for the listed roots, explicit denials of `~/.cloak`, extra paths and the keychain services placed last so they win, and `(deny network*)` unless `network: host`.
- A root that contains or sits inside a protected path, a relative path, a path with control characters, and `/` are refused; quotes in a path are escaped in the profile.
- `ServerSpec.confinement` is applied in `ClientPool._spawn` before any process is created; a refusal becomes a `DispatcherError` and the server never starts. `servers.yaml` accepts a `confinement:` block (invalid blocks are rejected, not ignored). Documented in `docs/CONFIGURATION.md`.
- Tests: 28 generator, pool and escape-test cases (27 run on Windows, 1 skipped) plus 5 configuration cases, all passing on Windows. **The hostile-server escape test (reads the vault, connects to a Unix socket and to the Control Room's loopback port) is written but skipped on Windows. It has not been run against `sandbox-exec` or `bwrap`, so whether those tools enforce the generated rules is NOT ESTABLISHED.** The macOS profile in particular is a conservative baseline written without a Mac and may need allowances to let some servers start.
- `network: host` makes the host's loopback, and so the Control Room, reachable from the server; the Control Room's own login still applies, but it is the one configuration that weakens the isolation.

**Anchoring (`ledger/anchoring.py`).** `cloak daemon --anchor-file PATH` appends a signed checkpoint (sequence number and hash of the newest entry) at start, every `--anchor-interval` seconds, and at shutdown; `cloak anchor` writes one by hand; `cloak verify --anchor-file PATH` checks them. Each record carries the digest of the one before it and is signed with the ledger key, so an edited, deleted or reordered record is detected. Checking the ledger against its anchors catches a ledger swapped for another valid one and a ledger rolled back. It refuses to anchor a ledger that does not verify or is behind its latest anchor, and refuses to extend a broken anchor file. Tests: 15 unit tests (each run in both connection modes, 30 cases), 2 CLI tests and an end-to-end stage in which a swapped ledger passes plain `cloak verify` and is caught by `verify --anchor-file`.
- **Limits, stated and pinned by a test.** Removing the newest records from the end of the file cannot be seen from the file alone, so the target must be on a separate medium or an append-only share. An attacker who also holds the signing key can forge both. The file is only as append-only as its location.

**Also.** Added `LedgerStore.tail()` and `entry_hash_at()` and `signing.public_key_id()`.

#### B-10: Control Room UI Polish
**Status:** DEFERRED by the user's decision (2026-12-02)
**Description:** Visual and accessibility polish of `controlroom/static/`. Not done: another developer is building the new UI in the top-level `frontend/` folder, and the dashboard served today is to stay as it is for now. Revisit when the new frontend lands; the security checks it must keep (strict CSP, `textContent`-only rendering, no inline scripts) are covered by `tests/unit/test_controlroom.py`.

---

**Last Updated:** [Date of C-00 integration]
