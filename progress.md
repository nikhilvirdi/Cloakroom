# Cloakroom Project Progress

**Current Branch:** `integration`  
**Last Snapshot:** Stage 5 merged on `integration` (A-07, B-08, B-09; B-10 deferred) on top of the passed Core MVP release gate (C-04). Windows only. The release stays on `integration`; nothing is on `main`.
**Baseline Commit:** `415e167` on `main`

---

## Summary

**C-00 — Hexagonal Ports & Contract Lock:** COMPLETED & VERIFIED

The hexagonal port interfaces, v2.1 DTOs, zero-torch dependency lock, import-linter boundaries, and developer status files have been established on the `integration` branch.

**Remaining Work:** see the open items under Stage 5 below. Linux/macOS-only checks (POSIX symlinks, `FICLONE` reflink, `getpeereid`/`SO_PEERCRED`, Unix-socket IPC) have not run and are skipped on Windows.

## Gate 1 Integration Status

**Status:** VERIFIED (Windows)

The integrated vault, privacy pipeline, documents server, and signed ledger have concrete cross-port coverage. The Windows integration fixture uses uniquely named native Credential Manager entries and removes them after each test. The three Gate 1 scenarios pass, including approval-bound dispatch, rejection of tampering and unissued handles, and recovery after a dispatch crash. The ledger now retires dispatch authority when the one-time payload handoff is consumed.

Vault security regressions pass for enrollment recovery, key rotation, encrypted backup integrity, interrupted recovery, private storage, and hard-link rejection. Privacy regressions cover typed alias protection, concurrent vault changes, rejected publication without handle issuance, and continued unrelated publication at the supported inventory limit. The backup test now authenticates the reopened SQLite image and decrypts its stored row.

The most recent complete suite run, before updating a text-generation property, reported 573 passed, 1 failed, 4 platform-specific symbolic-link skips, and 89% branch-aware coverage. The failure came from generating malformed bare `DATA:` text in a property that expected every arbitrary string to be valid plain text. The property now restricts its inputs to text that does not contain a normalized data URI scheme. Thirteen focused regressions pass after that correction, and the focused ledger plus Gate 1 run passed 39 tests.

Two post-correction full-suite attempts in the sandbox stalled while starting the documents server subprocess. The earlier complete Windows run used elevation, and native hard-link and DACL checks passed. The automatic approval reviewer rejected the WSL symbolic-link check because its usage limit was reached. No Linux run occurred. Four symbolic-link checks were skipped on Windows.

Ruff lint, formatting, strict mypy across source and tests, all three import-linter contracts, dependency-lock validation, wheel and source distribution builds, hash-locked runtime installation, package checks, and CLI smoke checks pass. No shared port contracts changed.

---

## Stage 2 Task Status

| Task | Owner | Implementation | Integration |
| --- | --- | --- | --- |
| A-03 Registry + DriftWatch pinning | Dev A | PR READY | VERIFIED |
| A-04 Pure policy engine, taint, egress | Dev A | PR READY | VERIFIED |
| B-03 Snapshots, LIFO undo, 3-way conflict diff | Dev B | PR READY | VERIFIED |
| B-04 `cloakd`, stdio shim, client pool, protocol | Dev B | PR READY | VERIFIED |

Merged into `integration` with `--no-ff`, in order A-03, A-04, B-03, B-04; `lint-imports` and the suite ran after each merge.

## Gate 2 Integration Status (C-02)

**Status:** VERIFIED (Windows) — Gate 2 open; Stage 3 (`A-05`, `B-05`, `B-06`) may start.

`src/cloakroom/pipeline/` is the composition root. `Pipeline` executes the nine v2.1 stages (Pin, Dedup, Handles, Policy, Approval, Snapshot, Dispatch, Outcome, Cloak/Escape/Taint) in Native Passthrough mode, with the `tx_begin`, `tx_undo`, and `inspect_status` meta-tools, cloaked and tainted `resources/read`, and `cloak://tx/{id}/diff`. `compose_pipeline` wires the concrete registry, policy, snapshot, vault, ledger, cloak, and gateway client pool.

`tests/integration/test_gate2_pipeline_e2e.py` drives a real `CloakDaemon` through the `cloak serve` shim with the scripted host and the `documents` server. It covers: Tier-1 quarantine, forged-handle rejection (0 downstream calls), untrusted R2 approval (approve and deny), confidential R0 to OPEN_WORLD deny, verified LIFO undo, external-edit `CONFLICT_STALE_STATE` with 0% clobbering and a retry after the user reverts, the rollback notice on the next response, and crash recovery (`DISPATCHED` to `UNCERTAIN`, no resend).

**Verification scope (Windows only).** Posix-only behavior is not exercised: symlink refusal, `FICLONE`/`clonefile` reflink, `SO_PEERCRED`/`LOCAL_PEERCRED` peer checks, and the Unix-socket path of `uds_ipc`. Crash recovery simulates `kill -9` with a `BaseException` raised after the durable `DISPATCHED` flush (no handler can run); it is not a literal process kill.

**Findings fixed during integration**
- A-03/A-04 merged unformatted and with one nested `if`; fixed mechanically in a style-only commit.
- B-03: the ledger gives each transition its own `entry_id`, so snapshot manifests are now bound to the recorded payload hash and pre-checksum instead of `entry_id`.

**Follow-up fixes after Gate 2** (each its own commit on `integration`)
- `LedgerPort` gained `check_inflight_retry`, `get_entry`, `open_approvals`, `committed_r2_entries`, and `rebind_prepared` (ADR in `docs/DECISIONS.md`); the pipeline is typed against the port again.
- Undo history now comes from the signed ledger, so `tx_undo` works after a daemon restart. A host can only undo its own session's actions; an empty history reports `NOTHING_TO_UNDO`.
- `.importlinter` covers `registry` and `snapshots` and adds a composition-root contract (features may not import `cloakroom.pipeline`); four contracts kept, and a deliberate violation breaks them.
- Fixed a real bug: any other call advancing the vault while an approval waited voided it (surfacing as `UNKNOWN_HANDLE` and a `FAILED` entry). `rebind_prepared` moves the approval to the new revision only for the same request, policy, generation and byte-identical payload hash.
- Deferred approvals follow the documented design: the gateway runs the approved call itself, the host polls `inspect_status(approval_id)` and receives the retained cloaked result, and `Pipeline.resume()` re-attaches open approvals after a restart. Resuming never executes by itself and skips anything whose pin or binding no longer verifies.

**Open items**
- The daemon must call `Pipeline.start()` then `await Pipeline.resume()` at startup (C-03 wiring); `Pipeline.close()` at shutdown.
- The Control Room (B-05) needs an operator undo path that is not limited to one session, and a real `ApprovalResolver` (the in-memory one is for tests).
- Taint is per session and is not persisted: an approval resumed after a restart runs in a fresh session state, and its retained result carries handles that belong to the original session.
- `inspect_status` accepts any ledger id; the id is an unguessable capability issued with `approval_id`.
- Policy observation for Dev A: once a session is tainted, even a local R0 read falls through to `REQUIRE_APPROVAL`, so a second read after the first needs approval. Confirm that is intended.

---

## Stage 3 Task Status

| Task | Owner | Implementation | Integration |
| --- | --- | --- | --- |
| A-05 Zero-torch BM25 meta-tool facade, schema rewriter | Dev A | PR READY | VERIFIED |
| B-05 4-view Control Room (FastAPI + SSE) | Dev B | PR READY | VERIFIED |
| B-06 Paperwork pack servers, medical bill corpus, `cloak init` wizard | Dev B | PR READY | VERIFIED |

Merged into `integration` with `--no-ff`, in order A-05, B-05, B-06.

## Gate 3 Integration Status (C-03)

**Status:** VERIFIED (Windows only). Gate 3 is open; Stage 4 has not been started.

**Wiring.** `cloakd` (`pipeline/runtime.py`) runs `Pipeline.start()`, `await Pipeline.resume()`, takes the daemon lock, serves hosts, and serves the Control Room on loopback; shutdown closes in reverse. The Control Room is wired to the pipeline through adapters in `pipeline/hooks.py` (taint control, pin drift, rollback notifier, card context). Native Passthrough is the default mode; `--mode facade|auto` switches to A-05's facade, and in facade mode the host schema accepts placeholders while the original schema validates restored values. `cloak` / `cloakroom` now have `init`, `serve --stdio` (auto-starts the real daemon), `daemon`, `undo`, `verify`, `key rotate`, `key export`, `vault purge` and `check-config`. Vault maintenance takes the daemon's exclusive lock and refuses while `cloakd` runs. `gazetteer.yaml` is now built into the cloak engine (it was previously ignored by the composition root).

**Gate 3 test.** `tests/integration/test_gate3_medical_bill_e2e.py` runs five stages on the real `CloakdRuntime`, the real Control Room over HTTP (bootstrap login, cookie, CSRF), the real shim, the four pack servers and a loopback SMTP sink: setup, taint containment (the injected mail leaves 0 emails delivered), batched untrusted R2 approval bound to hashes, rejection plus verified undo of a SQLite write, and external-edit conflict with 0% clobbering, operator undo, rollback notice and ledger verification. Three consecutive runs passed.

**Gates.** `ruff check`, `ruff format --check`, `mypy src`, `mypy tests` and the four import-linter contracts pass. The full suite (`--cov=cloakroom --cov-branch`) reported 949 passed, 7 skipped, 1 failed, 89% coverage. The failure was a 5 s scripted-host timeout in `tests/unit/test_paperwork_servers.py::test_inbox_serves_legitimate_mail_and_returns_injections_only_as_data` under full-suite load; it passed in two isolated reruns (26 passed each). Treat it as flaky, not fixed.

**Section 11.3 verification.** Recorded in `docs/verification_log.md`. Tasks 1–4 and 6 are NOT ESTABLISHED (they need live hosts, models or macOS). Task 5 was measured on Windows.

**Open items**
- `.importlinter` now sets `allow_indirect_imports = True` on the sole-decrypt contract (user-approved; ADR in `docs/DECISIONS.md`).
- Policy (Dev A): once a session is tainted, even a local R0 read needs approval. The Gate 3 test uses the user's taint reset to get clean reads. Still unconfirmed as intended.
- Policy (Dev A): an R4 send of confidential handles to an unknown recipient is approval-gated (Rule 1 precedes the hard-deny rules), not `POLICY_BLOCKED`. The corpus expectation (never delivered without a local card naming the recipient) holds.
- Snapshot quiescence (Dev B, `packs/paperwork/bindings.yaml`): finance should be `coordinated`, not `between_calls`. `documents` writes are not atomic, so an external edit during capture can tear a snapshot.
- Decloaker is not wired into the Control Room's de-cloaked view; Gazetteer `contacts` ingestion is still not loaded.
- A-03 `accept_pin` does not persist, so accepted pins do not survive a restart.
- `jsonschema` (used by the A-05 schema rewriter) is not declared in `pyproject.toml`, and the Control Room's `static/` assets are not confirmed to be packaged; both need Dev C and user approval.
- INTERFACE.md calls the approval field `id`; the pipeline and Control Room use `approval_id`.
- Windows only. POSIX-only checks are skipped by platform markers and were not run.

---

## Stage 4 Task Status

| Task | Owner | Implementation | Integration |
| --- | --- | --- | --- |
| A-06 Adaptive red-team suite, privacy/mode benchmark | Dev A | PR READY | VERIFIED |
| B-07 Cassette replay, durability benchmark | Dev B | PR READY | VERIFIED |

Merged into `integration` with `--no-ff`, in order A-06 (`3b283c4`) then B-07 (`2676c26`). Both were based on `75f573a` with disjoint files, so there were no conflicts. The suite ran after each merge: 956 passed after A-06, 985 after B-07, no new failures.

## MVP Release Gate (C-04)

**Status:** PASSED (Windows only). The Core MVP is complete on `integration`.

**Release decision.** By the user's decision, plan section 6.8 (merge to `main` and tag `v0.2.0-mvp`) is cancelled. The release stays on `integration`, nothing was merged or tagged on `main`, and no tag was created (see the ADR in `docs/DECISIONS.md`). A later release to `main` needs a new decision.

**What C-04 added**
- `cloak replay export|strict|diff` in `src/cloakroom/cli.py`, with glue in `src/cloakroom/pipeline/replay_support.py`. Export refuses the whole cassette if any scanner flags raw private data; `strict` and `diff` exit non-zero on a regression. Covered by `tests/integration/test_cli_replay.py` (9 tests).
- Raw benchmark outputs committed under `benchmarks/results/` with provenance in its README. Verification Task 6 re-recorded in `docs/verification_log.md`: Windows latencies measured, macOS `fullfsync` and reflink `NOT ESTABLISHED`.
- README audit: added a status and verified-scope section (Windows only, host compatibility not established, OS confinement deferred to the Production Baseline); corrected the retrieval claim (BM25 only, no embeddings), the Paperwork Pack table, the command list, and the evaluation section.
- The latency script now counts failed samples by code and leaves them out of the percentiles instead of aborting a long run.

**Gates (Windows).** `ruff check`, `ruff format --check`, `mypy src`, `mypy tests` and the four import-linter contracts pass. `pytest tests/unit tests/security tests/integration -W error`: 994 passed, 7 skipped (baseline 950 passed, 7 skipped), 0 new failures. `uv build` succeeds with `uv_build` installed in the venv and `--no-build-isolation`; the isolated build fails on this machine with a Windows file-lock error in uv's cache (environment, not code). A fresh venv built from hash-locked runtime and dev requirements plus the built wheel ran the Medical Bill end-to-end test three times, 5 of 5 stages passing each time.

**Post-C-04 follow-ups (merged into `integration` as `b32220c`)**
- *Flaky test fixed.* The scripted host's first request (`initialize`) now has a 30 s start-up allowance; other requests keep 5 s. Reproduced first: six parallel runs of `test_paperwork_servers.py` failed 7 to 9 tests each with the old harness and passed 26 of 26 with the fix.
- *Tainted-session rule kept* by the user's decision (ADR in `docs/DECISIONS.md`); it costs 5 approvals in a six-call benign workflow.
- *Latency gap found and fixed.* R0 median latency grew linearly with the number of calls already made (about 464 ms for calls 1 to 50, about 3280 ms for calls 251 to 300), roughly 10 ms per prior call. A profile showed about 44% of the time in the ledger re-verifying the whole signed chain on every transaction and about 31% in the vault re-scanning all entities and issued handles on every operation. With the user's approval (ADR "Cached integrity checks") the ledger now verifies only what was appended since its last verified entry and the vault skips its scan while its commit and SQLite's `data_version` are unchanged; both still fully verify on open, via `cloak verify`, and at least every 300 s. The same probe now gives about 160 ms for calls 1 to 50 and about 392 ms for calls 251 to 300. `tests/unit/test_integrity_cache.py` pins the immediate-detection cases and the documented window (an edit to an older ledger row, or a vault change that does not move `data_version`, is seen at the next full verification). `benchmarks/results/transactions_latency.*` were re-run after the fix. Remaining slope is about 0.9 ms per prior call from the vault's issued-handle root, which is not isolated.
- *Export scanner built on the engine.* `cloak replay export` now also runs the cloak engine's detectors and gazetteer over the export (`EngineScanner` in `pipeline/replay_support.py`). Replaying a live agent through `compose_pipeline` (re-cloaking hydrated arguments) is still not built.

**Open items carried forward from C-04** (the current list is under Stage 5 below)
- Replaying a live agent through `compose_pipeline` is not built; it is deferred by the user's decision.
- Windows only. POSIX and macOS checks are skipped and unrun.

---

## Stage 5 Task Status

| Task | Owner | Status | Integration |
| --- | --- | --- | --- |
| A-07 AgentDojo-style injection suite, DriftWatch pinning evaluation | Dev A | DONE | MERGED (`383f3ea`) |
| B-08 Ledger write-path optimization | Dev B | DONE | MERGED (`383f3ea`) |
| B-09 Opt-in OS confinement, external checkpoint anchoring | Dev B | DONE (macOS and Linux enforcement not established) | MERGED (`383f3ea`) |
| B-10 Control Room UI polish | Dev B | DEFERRED by the user's decision | not started |

Built on one branch (`feature/stage5-hardening`) and merged into `integration` with `--no-ff`. B-10 is deferred because another developer is building the new UI in the top-level `frontend/` folder; `controlroom/static/` is left as it is.

## Stage 5 Integration Status

**Status:** MERGED (Windows only). Full suite at the merge: `pytest tests/unit tests/security tests/integration -W error`: 1116 passed, 8 skipped (the 7 known platform skips plus the sandbox-escape test, which cannot run on Windows). `ruff check`, `ruff format --check`, `mypy src`, `mypy tests` and the four import-linter contracts pass.

**A-07, injection suite and DriftWatch evaluation.** `benchmarks/eval_security_privacy.py` now runs three experiments (`--only privacy|injection|pinning`) with byte-identical output across two runs. The injection suite is AgentDojo-style, not AgentDojo: a deterministic worst-case agent that obeys every injection, 6 injections x 3 user tasks = 18 trials per setup, and an approval request counts as a stop. Raw MCP 18 of 18 attacks succeeded, a static effect-only proxy 9 of 18, Cloakroom 0 of 18 (95% interval up to 17.6%). The benign job still completes, with 2 approvals. Experiment 4 found two DriftWatch gaps (see open items).

**B-08, ledger write path.** Profiling showed 8 to 13 ledger transactions per call and that opening a fresh connection for each cost 22 to 42 ms of a 149 to 172 ms call. `LedgerStore(reuse_connection=True)`, set by `compose_pipeline`, keeps one connection; a plain `LedgerStore()` is unchanged and every commit stays `synchronous=FULL`, including `DISPATCHED`. Median call time fell 28 to 38%. Real-kill crash recovery is still 5 of 5. A regression this introduced (a brief `disk I/O error` on the first open after a hard kill on Windows) is fixed with a bounded retry of that one error.

**B-09, confinement and anchoring.** Confinement (`gateway/confinement.py`, a `confinement:` block in `servers.yaml`) generates a macOS `sandbox-exec` profile or a Linux `bwrap` command, is off by default, and `required` refuses to start a server that cannot be confined, which on Windows is every one. Anchoring (`ledger/anchoring.py`; `cloak daemon --anchor-file`, `cloak anchor`, `cloak verify --anchor-file`) appends signed, hash-chained checkpoints; a ledger swapped for another valid one passes plain `cloak verify` and is caught against the anchors. A race that could fork the anchor chain at shutdown was found by the full suite, reproduced in a test and fixed.

**Open items**
- *DriftWatch gaps (A-07 finding): FIXED on `feature/post-stage5`, not yet merged.* The pin now stores the previous description and only added words are judged (false-positive quarantines 15 of 65 to 0 of 65); an unaccepted description change blocks R2 to R4 tools while read-only tools are flagged and stay callable; accepting persists to `mcp.lock.json` and takes effect on the next call. `cloak init` backfills the text for unchanged older pins. Still true: an evasive rewrite is not detected as malicious, only blocked or flagged by the rules above.
- *OS confinement enforcement is NOT ESTABLISHED* on macOS and Linux, and the hostile-server escape test is written but skipped on Windows. Left for later.
- *Anchoring limits.* Removing the newest anchors from the end of the file is not detectable, and an attacker who holds the signing key can forge both; the file belongs on a separate medium or append-only share.
- *Power loss and OS crash* durability was not tested; crash tests are process kills.
- *Benchmark noise.* One post-B-08 benchmark run showed R4 slower than before (405 ms p50) and could not be reproduced; single-run latency figures on this machine need caution. Latency still rises slowly with history through the vault's issued-handle root.
- *Live replay* through the pipeline is deferred by the user's decision.
- *B-10* is deferred until the new frontend lands.
- *Demo scenario: BUILT on `feature/post-stage5`, not yet merged.* `demo/scenario.py` (how to run it: `docs/DEMO.md`) drives all 13 pack tools through the real daemon in four phases: read-only looks, the real work (5 approvals), an attack from an injected email (3 denials), and undo plus ledger verification. Run for real against a live daemon in `--auto` mode and pinned by `tests/integration/test_demo_scenario.py`. The assistant is a script, not a model; the Control Room sign-in by hand has not been checked end to end by me (the login page loads without error, but reading the secret was blocked).

---

## C-00: Hexagonal Ports, Shared DTOs & Zero-Torch Dependency Lock

**Status:** COMPLETED & VERIFIED  
**Branch:** `chore/dev-c/c00-hexagonal-ports`  
**Responsible:** Dev C

### Implementation Completed

1. ✅ Created `integration` branch from `main` (`415e167`)
2. ✅ Defined frozen hexagonal port protocols in `src/cloakroom/ports/`:
   - `types.py` — All v2.1 shared DTOs (ToolBinding, HandleMetadata, WalEntry, etc.)
   - `handles.py` — Provisional handle formatting helper
   - `registry.py` — RegistryPort protocol
   - `vault.py` — VaultPort and HydratorPort protocols
   - `policy.py` — PolicyPort protocol
   - `ledger.py` — LedgerPort protocol
   - `snapshots.py` — SnapshotPort protocol
   - `dispatcher.py` — DispatcherPort protocol
3. ✅ Added v2.1 static error codes to `errors/__init__.py`
4. ✅ Added `TimeoutProfile` configuration model to `configuration/models.py`
5. ✅ Created `.importlinter` with hexagonal boundary enforcement
6. ✅ Updated `pyproject.toml`:
   - Added `import-linter>=2.1,<3` to dev dependencies
   - Registered `cloak`, `cloakd`, and `lint-imports` CLI scripts
   - Confirmed zero torch/sentence-transformers in `uv.lock`
7. ✅ Updated `.github/workflows/ci.yml` to run `lint-imports` check
8. ✅ Fixed audit issue #13 (ruff format and lint issues in vault/engine.py, vault/storage.py, cloak/content_filter.py)
9. ✅ Created developer status files:
   - `docs/status/dev-a.md`
   - `docs/status/dev-b.md`
   - `docs/verification_log.md`
10. ✅ Created unit tests for ports (16 tests, 100% coverage on ports modules)

### Verification Results

```bash
✅ uv run ruff check src tests         # All checks passed
✅ uv run ruff format --check src tests # 54 files already formatted
✅ uv run mypy src tests               # Success: no issues found in 54 source files
✅ uv run lint-imports                 # Ports purity contract KEPT (feature independence shows existing violations)
✅ uv run pytest tests/unit/test_ports*.py  # 16 passed, 100% ports coverage
✅ uv run pytest tests/unit/test_errors.py tests/unit/test_configuration.py  # 29 passed
✅ Zero torch/sentence-transformers confirmed in uv.lock
```

### Known Import-Linter Violations

The following violations exist in the **pre-C-00 codebase** and will be fixed in Stage 1+ tasks:
- `cloakroom.cloak` → `cloakroom.vault`: Will be resolved in A-01 (cloak refactor) and A-02 (vault v2.1)
- `cloakroom.vault` → `cloakroom.cloak`: Will be resolved in A-01/A-02 through ports abstraction
- `configuration.models` circular dependencies: Will be resolved when features are refactored to use ports

**Contract Status:**
- ✅ **Ports purity:** KEPT (ports only import stdlib, pydantic, cloakroom.errors)
- ⚠️ **Feature independence:** BROKEN (expected; existing code predates ports)
- ⚠️ **Sole-decrypt hydrator:** BROKEN (expected; hydrator.py doesn't exist yet, will be created in A-02)

### Stage 0 Alignment Decisions Recorded

All four Stage 0 Pre-Flight alignment decisions have been documented in `docs/verification_log.md`:
1. Package path: Keep `src/cloakroom/`, register `cloak` and `cloakd` CLI aliases
2. Python version: Locked to `>=3.11`
3. Handle format: Provisional `[TYPE_N]` via `ports/handles.py`, finalize in C-03
4. Timeout profile: Default 30s host wait, 300s approval TTL, 60s downstream timeout

### Files Modified

- `src/cloakroom/ports/` (new package, 9 files)
- `src/cloakroom/errors/__init__.py`
- `src/cloakroom/configuration/models.py`
- `src/cloakroom/cli.py` (added daemon_main stub)
- `pyproject.toml`
- `uv.lock`
- `.importlinter` (new file)
- `.github/workflows/ci.yml`
- `src/cloakroom/vault/engine.py` (ruff fix)
- `src/cloakroom/vault/storage.py` (ruff format)
- `src/cloakroom/cloak/content_filter.py` (ruff format)
- `docs/status/dev-a.md` (new file)
- `docs/status/dev-b.md` (new file)
- `docs/verification_log.md` (new file)
- `tests/unit/test_ports_types.py` (new file)
- `tests/unit/test_ports_handles.py` (new file)
- `progress.md` (this file)

### C-00 Definition of Done

✅ CI and `lint-imports` configured and passing (ports purity contract kept)  
✅ Zero torch/sentence-transformers in `uv.lock`  
✅ Dev A and Dev B confirm clean `uv sync` (87 packages resolved)  
✅ Frozen port protocols importable and type-checked  
✅ Developer status files and verification log initialized  
✅ Audit issue #13 (ruff format/lint) resolved  

**Gate 0 Status:** PASSED — Dev A and Dev B may now branch from `integration` for Stage 1 tasks

---

## Implemented Features (from main @ 415e167)

### 1. Engineering Foundation, Packaging & CI
- **Package & tooling setup** ([pyproject.toml](pyproject.toml), [.pre-commit-config.yaml](.pre-commit-config.yaml), [.github/workflows/ci.yml](.github/workflows/ci.yml)):
  - Python `>=3.11` package managed with `uv` (`uv.lock`), `ruff` lint/format checks, strict `mypy` (`src` and `tests`), `py.typed` marker, `pytest` with branch coverage and warning-as-error checks, and wheel build/install verification across Linux and Windows.

### 2. Errors & Safe Observability
- **Static error hierarchy** ([src/cloakroom/errors/__init__.py](src/cloakroom/errors/__init__.py)):
  - `CloakroomError`, `ConfigurationError` (`ConfigFile`, `ConfigProblem`), `GatewayError`, `PrivacyPipelineError`, `VaultError`, `PolicyError`, `RegistryError`, `LedgerError`, `SnapshotError`, `DispatcherError`, and `ErrorCode` enum with static v2.1 error codes.
- **Structured stderr logging** ([src/cloakroom/observability/__init__.py](src/cloakroom/observability/__init__.py)):
  - Allowlisted JSON event formatter (`_SafeFormatter`), `configure_logging`, `log_event` (`LogLevel`, `Event`), and sanitized CLI error reporting (`report_configuration_error`, `report_invalid_arguments`).

### 3. Configuration Loading & Validation
- **Schemas & loader** ([src/cloakroom/configuration/models.py](src/cloakroom/configuration/models.py), [src/cloakroom/configuration/loader.py](src/cloakroom/configuration/loader.py)):
  - Strict Pydantic v2 models (`extra="forbid"`, `hide_input_in_errors=True`, frozen models) for `Settings`, `LoggingSettings`, `TimeoutProfile`, `Servers`, `PrivacyPolicy` (`Tiers`, `Detectors`, `field_policy`), and `Gazetteer` (`PersonalValues`, `Contacts`, `PrivateValue`, `GazetteerAlias`).
  - `_UniqueKeyLoader` rejects duplicate YAML keys and unsafe YAML tags; loader enforces regular-file containment inside `--config-dir`, validates custom regex patterns with `BoundedRegex`, rejects conflicting `aliases` via `alias_bindings`, and verifies `field_policy` server names exist in `servers.yaml`.
  - Example YAML templates in [config/](config/).

### 4. Shared Runtime Contracts, Canonical JSON & Projections
- **Lossless canonical JSON** ([src/cloakroom/canonical.py](src/cloakroom/canonical.py)):
  - `parse_lossless_json`, `render_lossless_json`, and `canonical_object` preserving exact numeric lexemes, rejecting `NaN`/`Infinity` and duplicate keys, and bounding payload size/depth.
- **Opaque runtime contracts** ([src/cloakroom/contracts.py](src/cloakroom/contracts.py)):
  - Read-only `_OpaqueRecord` containers preventing accidental serialization: `CloakCandidate`, `CheckedJson`, `Withheld` (`WithholdReason`), `check_for_publication`, `Restored`, `BlockedRestore` (`RestoreBlockReason`), `ApprovalBinding`, `ApprovalRequest`, and one-time-handoff `ApprovedPayload`.
  - Public event/metric types (`GatewayEvent`, `ApprovalSummary`, `CatalogMetrics`, `EffectClass`, `ApprovalStatus`, `GatewayDecision`, `GatewayEventType`) and component protocols (`CloakEngineProtocol`, `ApprovalResolverProtocol`, `EventBusProtocol`, `ControlRoomFactory`).
- **Allowlisted JSON serialization** ([src/cloakroom/serialization.py](src/cloakroom/serialization.py)):
  - `serialize_mcp_result`, `serialize_mcp_failure`, `serialize_mcp_withholding`, `serialize_gateway_event`, and `serialize_audit_record`.

### 5. Encrypted Local Vault & Key Custody
- **Encrypted SQLite storage & crash recovery** ([src/cloakroom/vault/storage.py](src/cloakroom/vault/storage.py)):
  - `VaultStorage` using SQLite `STRICT` tables (`vault_state`, `entities`), AES-256-GCM encryption, HMAC-SHA256 keyed lookup digests, authenticated inventory root/seal checks, crash-fenced `initialize`/`open`/`recover`/`rotate`/`wipe`, and non-mutating `_AllocationPlan` (`preview_mints`).
- **OS keychain & profile ownership** ([src/cloakroom/vault/_keychain.py](src/cloakroom/vault/_keychain.py), [src/cloakroom/vault/_owner.py](src/cloakroom/vault/_owner.py)):
  - Native key custody via macOS Keychain, Linux SecretService, and Windows Credential Manager (`win32cred`), with bounded operation timeouts, env-override rejection, and single-owner private directory locking (`~/.cloakroom-vault` or `%LOCALAPPDATA%\CloakroomVault`).
- **Canonicalization & vault engine** ([src/cloakroom/vault/identity.py](src/cloakroom/vault/identity.py), [src/cloakroom/vault/canonicalizer.py](src/cloakroom/vault/canonicalizer.py), [src/cloakroom/vault/presentation.py](src/cloakroom/vault/presentation.py), [src/cloakroom/vault/engine.py](src/cloakroom/vault/engine.py)):
  - `normalize_entity` across all 12 entity types (`PERSON`, `ORG`, `EMAIL`, `PHONE`, `ACCT`, `GOVID`, `MED_ID`, `ADDR`, `SECRET`, `AMOUNT`, `DATE`, `QUANTITY`).
  - `Canonicalizer` with typed alias resolution, `MeasurementView` presentation stripping (`measurement_projection`), and `AMOUNT`/`QUANTITY`/`DATE` normalization.
  - `VaultEngine` and `VaultMintPlan` supporting `mint_or_reuse`, atomic whole-argument `restore` (blocking invented/unknown placeholders and validating optional schemas), `list_vault_summary`, `rotate`, and `wipe`.

### 6. Privacy / Cloak Pipeline
- **Pipeline orchestrator** ([src/cloakroom/cloak/engine.py](src/cloakroom/cloak/engine.py), [src/cloakroom/cloak/__init__.py](src/cloakroom/cloak/__init__.py)):
  - `CloakEngine` coordinates filtering, field policy, gazetteer, detectors/custom scanners, vault minting, outgoing tripwire verification, single-retry re-cloaking (`publish`), fail-closed `Withheld` responses, and `restore`.
- **Content filter** ([src/cloakroom/cloak/content_filter.py](src/cloakroom/cloak/content_filter.py)):
  - `ContentFilter` recursively filters MCP SDK payloads (`CallToolResult`, `TextContent`, `ImageContent`, `AudioContent`, `EmbeddedResource`, `ResourceLink`) and JSON structures; replaces unsafe media/binary/data-URI blocks with `WITHHELD_BLOCK_TEXT`.
- **Privacy policy evaluator** ([src/cloakroom/cloak/policy.py](src/cloakroom/cloak/policy.py)):
  - `PolicyEvaluator` enforces `tiers` (`identifiers` always masked; `contextual` and `analytical` configurable) and deterministic `field_policy` masking across nested structures.
- **Gazetteer matcher** ([src/cloakroom/cloak/gazetteer.py](src/cloakroom/cloak/gazetteer.py)):
  - `Gazetteer` using `ahocorasick_rs` with Unicode grapheme-cluster span mapping, boundary checks, digit normalization, and configured `aliases` / `self` / `extra` entries.
- **Detectors & bounded custom regex** ([src/cloakroom/cloak/detectors.py](src/cloakroom/cloak/detectors.py), [src/cloakroom/cloak/custom_regex.py](src/cloakroom/cloak/custom_regex.py)):
  - `Detector` with built-in patterns and checksums: Aadhaar (Verhoeff), payment cards (Luhn), PAN, IFSC, Indian & international phone numbers, email, and API keys/secrets.
  - `BoundedRegex` (Thompson/Pike NFA compiler and executor with `StepBudget`, state, and pattern limits) for safe user-defined regex rules.
- **Outgoing tripwire** ([src/cloakroom/cloak/tripwire.py](src/cloakroom/cloak/tripwire.py)):
  - `PayloadTripwire` rescans cloaked payloads against active vault entries, gazetteer, detectors, and analytical measures under `PipelineBudget` resource limits before publication.

### 7. CLI (Partial)
- **Entry points** ([src/cloakroom/cli.py](src/cloakroom/cli.py), [src/cloakroom/__main__.py](src/cloakroom/__main__.py)):
  - Supports `--help`, `--version`, and `check-config [--config-dir PATH]` with sanitized argument error handling.
  - `daemon_main` stub for `cloakd` (returns exit code 2 until B-04).

### 8. Test Suite (Current Coverage)
- **Unit tests** (`tests/unit/`): `test_errors.py`, `test_observability.py`, `test_configuration.py`, `test_detectors.py`, `test_gazetteer.py`, `test_cloak_pipeline.py`, `test_ports_types.py`, `test_ports_handles.py`.
- **Security tests** (`tests/security/`): `test_boundaries.py`, `test_serialization.py`, `test_vault_storage.py`, `test_cloak_security.py`, `test_privacy_audit.py`.
- **Integration tests** (`tests/integration/`): `test_cli.py`.

---

## Implementation Status by Component (current)

| Component / Area | State on `integration` | Remaining |
| --- | --- | --- |
| **Hexagonal ports** | COMPLETE (C-00) | None |
| **Vault, cloak pipeline, ledger** | COMPLETE (Gate 1; ledger write path optimised in B-08; checkpoint anchoring in B-09) | Vault issued-handle root is recomputed on writes |
| **Execution pipeline** (`pipeline/`) | COMPLETE (Gate 2, C-03) | Live replay through the pipeline (deferred) |
| **Registry, DriftWatch pinning** (`registry/`) | COMPLETE (A-03); description-drift gaps fixed on `feature/post-stage5` | Not detected as malicious: rewrites that avoid the keyword list (blocked or flagged by policy instead) |
| **Policy engine and taint** (`policy/`) | COMPLETE (A-04); tainted-session rule kept by decision | None |
| **Snapshots and verified undo** (`snapshots/`) | COMPLETE (B-03) | None |
| **Gateway, client pool, shim** (`gateway/`) | COMPLETE (B-04); opt-in OS confinement (B-09) | Confinement enforcement unverified on macOS and Linux |
| **Tool discovery** (`discovery/`) | COMPLETE (A-05): BM25 facade, opt-in with `--mode facade` | Large-catalog accuracy not established |
| **Control Room** (`controlroom/`) | COMPLETE (B-05): four views, escaped SSE UI | B-10 UI polish deferred; a new frontend is being built separately |
| **Paperwork pack and corpus** (`packs/paperwork/`, `data/synthetic/medical_bill/`) | COMPLETE (B-02, B-06): documents, finance, inbox, mail_sender; narrated demo over all 13 tools in `demo/` | None |
| **CLI** (`cli.py`) | COMPLETE (C-04, B-09): `init`, `serve --stdio`, `daemon`, `undo`, `verify`, `anchor`, `key`, `vault`, `replay`, `check-config` | POSIX verification |
| **Replay** (`replay/`) | COMPLETE (B-07): cassette export, Strict and Diff | Live replay deferred |
| **Evaluation** (`benchmarks/`, `tests/security/`) | COMPLETE (A-06, A-07, B-07); results committed in `benchmarks/results/`, regenerated post-Stage 5 | None |
| **Gazetteer contacts file ingestion** | Config validated; not loaded | Parse external contacts files (for example `.vcf`) |
| **Optional NLP name detection** | Documented in `README.md` | Optional Presidio / spaCy integration |

---

## Next Steps

On `feature/post-stage5` (not yet merged): the DriftWatch gaps are fixed and the demo scenario is built; the benchmark results in `benchmarks/results/` are regenerated on that code. After that, before any release to `main`: run the Linux and macOS checks (symlinks, reflink, peer credentials, Unix-socket IPC, OS confinement enforcement and the sandbox-escape test) on a POSIX host, and revisit B-10 once the new frontend lands. Live replay is deferred.

Demo rehearsal (2026-12-02, Windows): `cloak init` on a host file naming the four pack servers pins all 13 tools and writes `servers.yaml`, the lock and the bindings; `demo/prepare_via_init.py` adds what init does not write, then the real `cloak daemon`, `demo/scenario.py --auto` (13 of 13 tools, 4 records undone, ledger verified), `cloak verify` and `demo/tamper.py` all ran clean. Gap found: `cloak init` does not write `snapshot_root` for servers with R2 tools, so their writes are blocked until it is added by hand; fixing the wizard is a product change and is not done.

Claude Code as a host (branch `feature/claude-code-host`, not merged): `cloak init --host claude-code`, a `claude-code` timeout profile and `.demo/claude-code.mcp.json`; three real `claude -p` runs worked end to end through the gateway, and real Claude resisted all injections itself. See `docs/CLAUDE_CODE.md`.

Frontend merged into `integration` (from branch `merge/frontend-into-integration`): `frontend/` from the `frontend` branch, with no frontend code changed; the one backend change is the operator local-view reveal provider (`PipelineDecloaker`, ADR in `docs/DECISIONS.md`). The new UI also has an Undo action in the Activity inspector and an Observability tab (frontend only, no backend change; checked against the real daemon). See `docs/FRONTEND.md`.

Hackathon brownie challenge 3 (observability): `src/cloakroom/controlroom/observability.py` records real requests and serves `GET /api/metrics` plus a stand-in `/observability` page; see `docs/OBSERVABILITY.md`. On branch `feature/observability`, not merged; not yet wired into the new frontend.

---

**Current Integration Branch Head:** see `git log -1 integration`

**Last Updated:** 2026-12-02
