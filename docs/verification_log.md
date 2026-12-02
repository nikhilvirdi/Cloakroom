# CloakKernel Verification Log

**Purpose:** Record of empirical verification tasks and alignment decisions from Section 11.3 of the implementation plan.

---

## Stage 0 Pre-Flight Alignment (C-00)

**Date:** [Date of C-00 completion]  
**Responsible:** Dev C

### Alignment Decision 1: Internal Package Path vs. CLI Naming

**Decision:** Retain internal Python package directory `src/cloakroom/` during Core MVP to preserve Git blame and history. Register `cloak`, `cloakd`, and backward-compatible `cloakroom` CLI entry points in `pyproject.toml`.

**Rationale:** Avoid rename churn during parallel development. CLI names can differ from internal package structure.

### Alignment Decision 2: Python Version Specifier

**Decision:** Lock `requires-python = ">=3.11"` to match current `pyproject.toml`.

**Rationale:** Existing codebase and CI matrix target 3.11+. No v2.1 features require 3.12.

### Alignment Decision 3: Provisional Handle Format

**Decision:** Default to session-issued `[TYPE_N]` format (e.g., `[ACCT_1]`) matching current `vault/engine.py`. Isolate formatting behind `ports/handles.py::format_handle()`.

**Rationale:** Defer final format decision (`[ACCT_1#k3f]` vs. `[ACCT_1]`) to Task C-03 Verification Task #4. Single helper enables easy migration.

### Alignment Decision 4: Initial Approval Wait Profile

**Decision:** Default `config/` timeout settings:
- `host_wait_seconds = 30`
- `approval_ttl_seconds = 300`
- `downstream_timeout_seconds = 60`

**Rationale:** Conservative defaults for desktop deployment. Subject to empirical host profiling in Task C-03 Verification Task #3.

---

## Gate 1 Verification (C-01)

**Status:** NOT STARTED

---

## Gate 2 Verification (C-02)

**Status:** NOT STARTED

---

## Gate 3 Verification (C-03)

**Date:** 2026-12-01
**Responsible:** Dev C
**Environment:** Windows 10 Pro 10.0.19045, Python 3.12.15, SQLite 3.53.1. Windows is the only platform exercised; POSIX-only checks are skipped by platform markers and were not run.

### Scaffold acceptance

| Item | Result | Evidence |
| :--- | :--- | :--- |
| Medical Bill workflow passes 3 consecutive runs | PASS | `tests/integration/test_gate3_medical_bill_e2e.py`: 5 stages, 3 consecutive runs of 5 passed (56.19 s, 56.38 s, 56.13 s). Real `CloakdRuntime`, real Control Room over HTTP, scripted host through the real shim, four pack servers, loopback SMTP sink. This is test wall-clock time, not a 4-minute human workflow measurement. |
| Zero torch / sentence-transformers in `uv.lock` | PASS | `grep -c "torch\|sentence-transformers" uv.lock` returned 0. |

### Section 11.3 Mandatory Pre-Release Verification Tasks

#### Task 1: MCP Spec & Host Feature Audit
- **Date:** 2026-12-01
- **Method:** Not executable here. Needs current production builds of Claude Desktop and Cursor and a probe server for `input_required`, `subscriptions/listen`, tasks, `elicitation`.
- **Observation:** none.
- **Verdict:** NOT ESTABLISHED. Cloakroom keeps `pending_approval` + `inspect_status` as the only approval flow, per the locked decision.

#### Task 2: Prior-Art Verification
- **Date:** 2026-12-01
- **Method:** One web search on Invariant Labs `mcp-scan` and its gateway. No product was installed or run.
- **Observation (secondary sources only, not verified against vendor pages):** mcp-scan has a proxy mode that rewrites host MCP configs to route traffic through a local gateway, with YAML guardrails (PII, secrets, tool restrictions, custom policies) and tool pinning by hash. Sources disagree on whether custom guardrails run fully offline. One third-party blog says Invariant was acquired by Snyk and the scanner became Snyk Agent Scan, needing a Snyk API token and sending tool names and descriptions to Snyk. Competing local MCP proxies were not audited.
- **Verdict:** NOT ESTABLISHED. The Section 2 comparison table must not be updated from these notes until checked against primary sources and a hands-on run.
- **Sources:** https://invariantlabs.ai/blog/introducing-mcp-scan, https://deepwiki.com/invariantlabs-ai/mcp-scan/5-security-features, https://stytch.com/blog/mcp-scan/

#### Task 3: Host Timeout & Transport Profiling
- **Date:** 2026-12-01
- **Method:** Not measured. Needs instrumented runs in Claude Desktop and Cursor. A web search returned only user bug reports and forum threads.
- **Observation (secondary, conflicting):** reports describe tool-call cut-offs near 60 s, near 4 minutes on Windows Desktop, and about 5 minutes. Whether `notifications/progress` extends the timeout in either host is unconfirmed; one Cursor thread reports a timeout despite progress updates. No official documentation was found. Local Streamable HTTP support was not examined.
- **Verdict:** NOT ESTABLISHED. Defaults stay at `host_wait_seconds = 30`, `approval_ttl_seconds = 300`, `downstream_timeout_seconds = 60`. No default was changed.
- **Sources:** https://claudeissues.com/issue/63379-bug-desktop-app-cancels-stdio-mcp-tool-calls-at-60s-and-ignores-mcp-tool-timeout, https://forum.cursor.com/t/mcp-timeout-happens-even-when-sending-back-updates-via-progress-token/145697

#### Task 4: LLM Handle-Format Usability Test
- **Date:** 2026-12-01
- **Method:** Not executable here. Needs live Claude, Gemini, OpenAI and local 7B–8B models copying handles into JSON tool arguments.
- **Observation:** none.
- **Verdict:** NOT ESTABLISHED. The handle format stays `[TYPE_N]` (e.g. `[ACCT_1]`), isolated behind `ports/handles.py::format_handle()`. The Gate 3 test shows the pipeline round-trips this format through a real host session, which says nothing about model behaviour.

#### Task 5: Reference Server Snapshot Quiescence Audit
- **Date:** 2026-12-01
- **Method:** A throwaway script (not committed) ran against the pack's own seed data and the same stdlib `sqlite3` backup API the SQLite snapshot backend uses. The `documents` server write path (`Path.write_text`) was replicated by a writer thread. The writer looped for 5–8 s while a reader sampled. Single machine, single run, NTFS.
- **Observation:**
  - `documents`: plain `write_text` (truncate then write, not atomic). With a concurrent writer, 1135 of 1136 reads of a 2 MB file were torn or partial. With no writer running, 0 of 200 were.
  - `finance` (SQLite, `journal_mode = delete`, WAL not tested): while another connection inserted 1878 rows, 60 online-backup copies had 0 integrity-check failures. 60 raw file copies also had 0 failures, but that is a sample, and a raw copy carries no guarantee.
  - `inbox`: no write tool is bound, so it has nothing to snapshot (7 `.eml` files, read-only).
- **Verdict (measured scope only):**
  - `documents` needs real quiescence: the file must not change while it is captured. `between_calls` is correct only if nothing else writes the folder, so a user editing a file concurrently could produce a torn snapshot. Not fixed.
  - `finance` is safe under the online backup API in rollback-journal mode. `coordinated` (online backup) is the right model, and the backend already uses it. The curated binding says `between_calls`; recommendation: change it to `coordinated`. `packs/` is Dev B's, so it was left unchanged.
  - `inbox`: not applicable.
  - WAL-mode databases, other filesystems, and larger or longer runs: NOT ESTABLISHED.

#### Task 6: Durability Latency Measurement
- **Verdict at C-03 (kept):** NOT ESTABLISHED. The task specifies macOS with `fullfsync`; only Windows was available.
- **Re-recorded at C-04 (2026-12-02), Windows only.**
- **Method:** `benchmarks/eval_transactions_latency.py --sync-contrast`, one run at default sizes, through the production composition root with an isolated vault and ledger key. Raw output: `benchmarks/results/transactions_latency.json` and `.csv`, with provenance in `benchmarks/results/README.md`.
- **Observation, `synchronous=FULL` (the ledger's real setting), 100 samples each, nearest-rank, milliseconds:**

  | Class | p50 | p95 | p99 | Failed samples |
  | --- | --- | --- | --- | --- |
  | R0 | 685 | 1177 | 1395 | 0 |
  | R2, AES-GCM sealed copy of a 64 KiB file | 2103 | 3680 | 5850 | 0 |
  | R4 (loopback SMTP, instant approval) | 3963 | 5533 | 7371 | 0 |

  With 100 samples p99 is effectively the slowest sample. A non-production `synchronous=OFF` contrast run gave figures of the same order and no clear difference, so no durability-cost conclusion is drawn.
- **Observation, other measurements in the same run:** 5 of 5 hard-killed processes recovered as `UNCERTAIN` with a verifying chain and nothing resent; 20 of 20 external-edit-then-undo trials reported `CONFLICT_STALE_STATE` with 0 clobbered (Wilson 95% upper bound 16.1%); single-argument replay mutations were detected at the exact index in 4 of 4 cases (a small sample).
- **Not established:** R2 reflink latency (no reflink on Windows), `fullfsync` ON and OFF (a macOS-only pragma), and any POSIX or macOS figure.
- **Caveat on the figures:** a 20-sample smoke run on the same machine, not committed, gave much lower medians (R0 about 213 ms, R4 about 857 ms). Why this run is slower (ledger growth during the run, machine load, or something else) was not investigated and is `NOT ESTABLISHED`. These are measurements of one run on one machine, not a performance budget.
- **Verdict:** measured for Windows as above; `NOT ESTABLISHED` for macOS `fullfsync` and for reflink.
- **Superseded, post-C-04 (2026-12-02).** The caveat above was investigated. Latency grew linearly with the number of calls already made (about 464 ms for calls 1 to 50, about 3280 ms for calls 251 to 300), because the ledger re-verified its whole signed chain and the vault re-scanned all entities and issued handles on every operation. After the cached integrity checks (ADR in `docs/DECISIONS.md`) the same 300-call probe gave about 160 ms for calls 1 to 50 and about 392 ms for calls 251 to 300, and the benchmark was re-run. `benchmarks/results/transactions_latency.json` and `.csv` now hold the re-run; the table above is kept as the earlier, growth-inflated measurement. New `synchronous=FULL` figures, 100 samples each, nearest-rank, milliseconds, 0 failed samples:

  | Class | p50 | p95 | p99 |
  | --- | --- | --- | --- |
  | R0 | 186 | 230 | 242 |
  | R2, AES-GCM sealed copy of a 64 KiB file | 232 | 338 | 422 |
  | R4 (loopback SMTP, instant approval) | 270 | 354 | 390 |

  The other measurements in the re-run were unchanged: 5 of 5 hard-killed processes recovered safely, 20 of 20 edit-then-undo trials reported a conflict with 0 clobbered, and 4 of 4 replay mutations were detected at the exact index. Latency still rises slowly with history (about 0.9 ms per prior call in the 300-call probe) because the vault recomputes its issued-handle root on writes; that term is not isolated by this run. Still `NOT ESTABLISHED`: reflink, `fullfsync`, and any POSIX or macOS figure.

---

## Stage 5 (A-07, B-08, B-09)

**Date:** 2026-12-02. Windows only.

- **OS confinement enforcement: NOT ESTABLISHED.** The macOS profile and Linux `bwrap` command lines are generated and their shape is tested, but they were not run on macOS or Linux. The hostile-server escape test exists and is skipped on Windows. Windows has no confinement mechanism here, and a `required` server is refused.
- **Injection suite (A-07):** a worst-case scripted agent over this repository's own six injections and three user tasks, 18 trials per setup: Raw MCP 18 of 18 attacks succeeded, a static effect-only proxy 9 of 18, Cloakroom 0 of 18 (95% interval up to 17.6%). It is AgentDojo-style, not AgentDojo, and says nothing about a real model.
- **DriftWatch (A-07):** as first measured, with no pattern declared 15 of 65 benign dynamic descriptions (23.1%) quarantined a tool, all from three tools whose own descriptions already contain a trigger word, and a rewrite that avoided the keyword list left the tool callable. **Fixed afterwards** (ADR "DriftWatch description drift"): with the old description stored in the pin, 0 of 65 benign changes are quarantined; every unaccepted description change on the 5 write tools is blocked until accepted and the 8 read tools are flagged but callable; structural and clear semantic rug pulls are still always quarantined (143 of 143). An evasive rewrite is still not detected as malicious (0 of 78 quarantined).
- **Benchmark results regenerated (post-Stage 5, 2026-12-02), Windows only:** `benchmarks/results/` now holds a run on the final code (stored-description DriftWatch, connection reuse, anchoring). `synchronous=FULL`, 100 samples each, p50 / p95 / p99 ms: R0 142 / 179 / 194, R2 164 / 183 / 270, R4 188 / 229 / 323, 0 failed; `synchronous=OFF` (not production) p50 145 / 158 / 177. Ledger profile per call: about 54 to 83 ms before, 10 to 13 ms after connection reuse. Unchanged: 5 of 5 kill recoveries, 20 of 20 conflicts with 0 clobbered, 4 of 4 replay mutations at the exact index, injection suite 18 / 9 / 0 of 18 for Raw MCP / static effect-only proxy / Cloakroom. DriftWatch with a stored description: 0 of 65 benign dynamic changes quarantined; the cost of the block-writes policy is that 25 of 65 benign description changes on write tools are blocked until a person accepts them (read tools are flagged only). The earlier run in this stage that showed R4 p50 405 ms was noise from machine load and is not in the results. One machine, one run each.
- **Ledger write path (B-08):** per call the ledger cost about 54 to 83 ms of 149 to 172 ms before and 11 to 16 ms of 106 to 115 ms after connection reuse; every commit stayed `synchronous=FULL`. Real-kill recovery 5 of 5. One full benchmark run showed R4 slower than before (p50 405 ms) and could not be reproduced; benchmark latency is noisy on this machine.
- **Checkpoint anchoring (B-09):** a ledger swapped for another valid one passes `cloak verify` and is caught by `cloak verify --anchor-file`. Power-loss and OS-crash durability were not tested.

---

## MVP Release Gate (C-04)

**Status:** NOT STARTED

---

## Production Release Gate (C-05)

**Status:** NOT STARTED

---

**Maintenance Notes:**
- Each verification task records: Date, Status, Evidence, Pass/Fail criteria
- Alignment decisions are immutable after gate closure
- Empirical measurements updated with actual benchmark results
