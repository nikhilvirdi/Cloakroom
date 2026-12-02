# Cloakroom

## Architecture decisions

This document records the design decisions behind Cloakroom and the alternatives considered. It describes the intended architecture, not evidence that every decision has been implemented or validated.

## Gateway and trust boundary

### A single MCP gateway

Cloakroom is an MCP server to the host and an MCP client to the downstream servers. The host sees three meta-tools: `discover_tools`, `invoke_tool` and `inspect_status`.

The gateway is the common point at which tool discovery, privacy policy and approval rules are applied. Wrapping downstream servers allows existing integrations to be used without modifying their implementations.

The alternative was to expose every downstream tool directly to the host. That would retain the full tool catalog in the host-facing interface and complicate enforcement of a common placeholder and approval policy. The gateway design requires an extra discovery and invocation step, and its protection applies only to traffic routed through it.

### Protocol compatibility

The gateway relies on `tools/list` and `tools/call` for its tool interface. Newer multi round-trip request features are not a dependency because support in the target host has not been verified.

Approvals use an independent local dashboard and deferred status retrieval. Native multi round-trip support can be considered later if it proves compatible with the required approval boundary.

## Privacy and restoration

### Deterministic decisions in the trust path

The assistant does the thinking; deterministic code guards the doors. The cloak pipeline and policy engine use inspectable rules to decide what to mask and whether a call may execute.

A local language model was considered as a deeper scrubber. It was removed from the initial design because its decisions would be harder to reproduce and audit, and it would add inference overhead. A later additive-only detector may propose additional masks, but it must never remove a mask required by policy.

The embedding model used for tool discovery is separate from the privacy and approval decisions. Optional statistical name recognition is also a detection aid, not an authority for permitting disclosure.

### Personal gazetteer and tripwire

Generic detectors recognise formats and some names, but they do not know the user's aliases, contacts or addresses. Cloakroom adds a personal gazetteer and uses Aho-Corasick matching to identify known values across payloads.

The tripwire checks the final host-bound payload against real values known to the vault and gazetteer. If re-cloaking does not clear a hit, the payload is withheld. Pipeline errors also withhold data.

This decision reduces reliance on generic detection alone. It cannot establish that an unknown private value has been recognised. The leak experiment includes an ablation to measure the gazetteer's contribution.

### Filter unsupported content

Text and structured JSON are in scope. Images and binary blocks are withheld because the initial system does not have a reliable way to scrub private values from pixels or arbitrary binary formats.

This reduces the number of data paths that could bypass text masking, at the cost of excluding scanned documents from the initial workflow. Errors and tool descriptions are included in the cloak pipeline because they may contain private values too.

### Typed, stable placeholders

Placeholders use the `[TYPE_N]` form. The earlier angle-bracket format was dropped because some chat interfaces may interpret it as HTML. Rendering and round-trip behaviour still need to be checked in the target host.

The vault reuses mappings across downstream tools and conversations. Explicit aliases and canonical matching are used in place of fuzzy name merging. A wrong merge may restore the wrong person's value; separate tokens for the same person are preferable to an incorrect merge.

Stable tokens support cross-record comparison, but they also permit linkage across conversations. Wipe and rotation controls give the user control over the mapping lifecycle.

### Persistent encrypted vault

The vault uses SQLite, AES-256-GCM for encrypted values and keyed HMAC for lookups. The encryption key is held in the operating system keychain.

An in-memory-only vault was rejected because conversations can outlive the gateway process. Session-specific handles were also dropped for the initial single-user design. Keeping the vault persistent introduces key management and storage requirements that must be tested.

### Effect-gated restoration

Unrestricted restoration would let an injected instruction cause the gateway to insert real private values into an outward action. The policy engine therefore classifies the tool before permitting execution with restored values.

| Effect | Decision |
| --- | --- |
| `read` | Automatic execution |
| `local_write` | Automatic execution and audit event |
| `external` | Require user approval |
| `unknown` | Require user approval |

The classification comes from explicit configuration, server annotations and the default, in that order. Annotations are hints, not guarantees. Incorrect classification remains a security risk, and the distinction between a genuinely local write and a synchronised or remote write must be maintained.

### Out-of-band, payload-bound approval

The Control Room is the approval channel. Approval through the assistant's chat was rejected because an assistant influenced by injected text must not be able to answer on the user's behalf.

The user sees the actual payload and recipient. Approval is bound to a hash of that payload so that a different payload cannot execute under the same decision. Unanswered requests expire as denials. Deferred execution and `inspect_status` allow the host to recover the result when waiting for a human would exceed the host's call timeout.

The exact replay, concurrency and recovery rules require implementation and testing. A user can still approve an unsafe request; the gateway does not eliminate that risk.

## Tool discovery

### Hybrid retrieval

Discovery combines BM25 with embeddings from `all-MiniLM-L6-v2` using reciprocal rank fusion. BM25 captures exact vocabulary; the embedding search addresses paraphrases such as bill and invoice.

A cross-encoder reranker was considered and removed because its additional dependencies and latency were not justified for the intended catalog size. This is a design judgement, not a measured comparison. The discovery evaluation will compare BM25 and hybrid retrieval over the same tasks.

### Rewritten schemas and relations

Tool cards remove constraints such as `format: email` from parameters that may contain placeholders. The card tells the assistant that placeholders are accepted. Downstream calls still need to satisfy the original tool contract after restoration.

A small configuration map describes common tool relationships. The assistant can discover more tools when needed. This replaces the earlier schema-compatibility DAG and multi-tier inference design, which would increase implementation cost for the initial set of servers.

Signed capability cards and unverified caching fields were also removed. Tool-description pinning with re-approval remains a planned protection against changes to downstream definitions.

### Measured token exposure

Reducing tool exposure is a secondary benefit of the gateway. The project does not assume that tool search is unique to Cloakroom or that fewer definitions always improve task completion.

Evaluation uses the real catalog first. Larger catalogs containing synthetic filler tools are used only in a labelled scaling experiment. Token counts are approximate because the gateway uses a stand-in tokenizer.

## Local application and onboarding

### Control Room

The intended dashboard uses FastAPI, uvicorn, server-sent events and a single HTML/JavaScript page. It runs inside the gateway process on loopback with a random per-launch token.

A React and Cytoscape dashboard was considered when the design included a tool dependency DAG. Removing the DAG removed the reason for that visualisation stack. The Control Room instead concentrates on the live view, approval inbox, vault controls, catalog meter and audit log.

The audit log stores metadata and cloaked cloud-view payloads. The local view is reconstructed from the vault. The application must not deliberately persist raw tool payloads in diagnostic logs.

### Paperwork Pack

The Paperwork Pack provides local MCP servers for documents, bank CSV exports, contacts, notes and mail drafts. This gives the gateway a concrete everyday workflow instead of requiring users to assemble a set of integrations themselves.

The default workflow creates a local draft for the user to review and send. Real Gmail draft integration is a possible later extension and would require its own effect classification because writing to a remote service crosses the local boundary.

### Import existing configuration

The intended `cloakroom init` command imports the host's MCP configuration, backs it up and replaces the host's downstream entries with one gateway entry. It also offers to build the personal gazetteer from a local profile and contacts file.

This avoids requiring users to reconfigure every server manually. The command must preserve the existing configuration on failure; its behaviour still needs to be verified on the target operating systems and host.

## Technology choices

| Choice | Rationale |
| --- | --- |
| Python 3.11 or later | The privacy and retrieval libraries are Python-first |
| Official MCP SDK | One SDK for the gateway's server and client roles |
| FastAPI, uvicorn and SSE | Local dashboard with a small dependency footprint and event streaming |
| SQLite | Embedded transactional storage |
| `cryptography` and `keyring` | Authenticated encryption, keyed hashing and OS key management |
| `pyahocorasick` or `ahocorasick_rs` | Multi-pattern gazetteer matching |
| `rank-bm25` and `sentence-transformers` | Lexical and embedding retrieval on CPU |
| Optional Presidio and spaCy | Additional recognition of unknown names |
| pytest, Ruff, mypy and GitHub Actions | Automated testing, linting, type checking and CI |

The design no longer depends on Apple Silicon, MLX or a local generative model. The choice between the two Aho-Corasick libraries and exact dependency versions has not been finalised.

## Ledger port queries for the execution pipeline

**Status:** accepted (C-02 follow-up). **Affects:** `ports/ledger.py` (Dev C), `ledger/` (Dev B).

The nine-stage pipeline needs to read the signed ledger in ways the frozen `LedgerPort` did not expose, so it was typed against the concrete `LedgerStore`. The port gains five additive, backward-compatible methods and the pipeline depends on the port again:

| Method | Reason |
| --- | --- |
| `check_inflight_retry` | Find the unresolved entry for a retried transport request |
| `committed_r2_entries(tx_id)` | Undo a transaction after a restart, without in-memory history |
| `get_entry(entry_id)` | `inspect_status` reports outcomes and retained cloaked results |
| `open_approvals()` | Resume deferred approvals after a restart and feed the Control Room |
| `rebind_prepared(old, new)` | Keep an approval valid when the vault revision advances while it waits |
| `recent_entries(limit, before_seq)` | Read-only, paged timeline for the Control Room (B-05); changes no state |

`rebind_prepared` is the only method that changes authorization state. It is allowed only for an approval-bound entry that is unexpired and not dispatched, and only when the re-hydrated payload hash is identical and the vault generation is unchanged. The approval binds the hash of the exact bytes, not the vault revision, so this cannot widen what was approved. Each method lands with its own tests in a separate commit.

## Execution pipeline (Gate 2) decisions

**Status:** accepted (C-02 and follow-ups). **Owner:** Dev C (`pipeline/`). Dev A and Dev B implement against these rules; a change needs a Dev C ADR commit first.

### Composition and layering
- `cloakroom.pipeline` is the only place that imports concrete features together (with `cloakroom.cli`). `.importlinter` enforces it: features may not import sibling features or `cloakroom.pipeline`, and `registry` and `snapshots` are covered by the independence and sole-decrypt contracts.
- The pipeline depends on `LedgerPort`, `PolicyPort`, `RegistryPort`, `SnapshotPort`, `DispatcherPort`, `VaultPort`, `RestrictedHydrationPort`, `HydratorPort`. `compose_pipeline` builds the concrete adapters. **Dev A and Dev B must keep their adapters satisfying these ports; a conformance test covers the ledger.**

### Host-facing surface (Native Passthrough)
- Downstream tools are listed as `server_id.tool_name`; server ids use letters, digits, `_` and `-` only. `tx_begin`, `tx_undo` and `inspect_status` are reserved meta-tool names. Tools whose pin is quarantined are not listed and never dispatch.
- Errors the host can act on use the static codes from `errors.ErrorCode`. `PENDING_APPROVAL` is a tool-level error result with `structuredContent.approval_id`, not a JSON-RPC error. `CONFLICT_STALE_STATE` is a tool-level error with a `cloak://tx/{id}/diff` reference.
- Only results of reads (R0/R1) and resource reads taint a session. The fixed confirmation of a local write does not. `tx_begin` never resets taint. Tainted sessions fall through to `REQUIRE_APPROVAL` for local reads too (kept by the user's decision; see Post-MVP follow-up decisions).
- Results are escaped (`escape_untrusted_text`), cloaked and recorded with `record_cloaked_result`. The conflict diff is cloaked before it can reach the host and contains no raw paths.

### Snapshots and undo (Dev B)
- Relative snapshot locators resolve under a per-server root in `PipelineConfig.snapshot_roots` and may not escape it.
- A snapshot manifest is bound to the ledger record by the hydrated payload hash and pre-checksum, **not** by `entry_id`, because every ledger transition has its own `entry_id`. `record_compensation` accepts a request id or any of its row ids.
- Undo history is read from the signed ledger (`committed_r2_entries`), so it survives a restart. A host may undo only its own session's actions; an empty history returns `NOTHING_TO_UNDO`. A conflict changes nothing and leaves entries `COMMITTED` so the undo can be retried; the Control Room needs an unrestricted operator undo (B-05).

### Approvals and deferred execution (Dev B, Dev A)
- Policy returns the decision; the approval is bound to the hash of the exact hydrated bytes. The host waits `host_wait_seconds`; past that the gateway keeps running the call and returns `PENDING_APPROVAL`. The gateway executes the approved payload itself and the host polls `inspect_status(approval_id)` for the status and retained cloaked result. `inspect_status` reports only and cannot approve or execute.
- The Control Room (B-05) implements `ApprovalResolver.await_decision` and must return decisions bound to `challenge.call.hydrated_payload_hash`. An unanswered approval expires as a denial.
- If other calls advance the vault while an approval waits, the pipeline re-prepares the call and uses `rebind_prepared`; if the re-hydrated hash differs the approval is void. Dev B owns the ledger rule: same request, policy, generation, identical hash, unexpired, undispatched, forward revision.
- After a restart `Pipeline.resume()` rebuilds open approvals from the ledger, re-verifies the pin and binding, and waits for the operator again. Resuming never executes by itself. `Pipeline.start()` recovers `DISPATCHED` to `UNCERTAIN`; `Pipeline.close()` stops waiting tasks. The daemon wiring (C-03) calls `start`, `resume`, and `close`.

### Known limits
- Taint is per session and not persisted; an approval resumed after a restart runs in a fresh session and its retained result carries the original session's handles.
- `inspect_status` accepts any ledger id; the id is an unguessable capability issued with `approval_id`.
- Verified on Windows only. POSIX symlinks, reflink, peer-credential reads and Unix-socket IPC are untested.

## Gate 3 wiring decisions (C-03)

**Status:** accepted by the user during C-03. **Owner:** Dev C (`pipeline/`, `cli.py`).

- **Indirect imports.** `.importlinter` sets `allow_indirect_imports = True` on the sole-decrypt contract. `cloakroom.cli` stays forbidden from importing `vault.storage` or `vault.engine` directly; it may reach them only through the `cloakroom.pipeline` composition root.
- **`cloak key rotate`** rewraps data keys under a new keychain master key by default, so existing placeholders keep working. `--retire-placeholders` also re-keys retained values and retires every earlier placeholder, and asks for confirmation.
- **`snapshot_root`.** A server in `servers.yaml` names where its files live with an explicit `snapshot_root` key. R2 snapshot targets resolve under it; a server without one has no R2 tools.
- **Vault maintenance** (`key rotate`, `key export`, `vault purge`) takes cloakd's exclusive daemon lock and refuses while the daemon runs. Backup passphrases are read from the terminal, never from the command line.
- **`gazetteer.yaml`** is built into the cloak engine by the composition root. Contacts import from the gazetteer's `contacts` source is not wired.

## C-04 release decisions

**Status:** accepted by the user during C-04. **Owner:** Dev C.

- **The MVP release stays on `integration`.** Plan section 6.8 (merge to `main` and tag) is cancelled by the user's decision. Nothing is merged to `main`, no tag is created, and no tag or branch other than `integration` is pushed. The release is recorded in `progress.md` and this file only. A later release to `main` needs a new decision.
- **`cloak replay`** has three subcommands. `export` writes a cloaked cassette from a ledger (scanners: known protected values from the gazetteer if `--config-dir` is given, email shapes, and digit runs of nine or more; any hit refuses the whole export). `strict` and `diff` replay a second cassette's calls, in order, against a recording (`--against`). Both exit non-zero when the replayed run regressed: any divergence for `strict`; any unseen call or a positive policy-violation delta for `diff`. The glue is `pipeline/replay_support.py`; `replay/` stays free of feature imports.
- **Benchmark results** are committed as the raw outputs of `benchmarks/eval_security_privacy.py` and `benchmarks/eval_transactions_latency.py`. The scripts refuse to write under `benchmarks/results/`, so Dev C runs them to a scratch path and copies the files. The latency script counts failed samples by error code and leaves them out of the percentiles instead of aborting.
- **`uv build` needs `uv_build` installed in the venv on this machine** and is run with `--no-build-isolation`, because the isolated build fails extracting its backend into uv's cache with a Windows file-lock error (os error 32). This is an environment workaround; `pyproject.toml` and `uv.lock` are unchanged.

## Post-MVP follow-up decisions

**Status:** accepted by the user after C-04. **Owner:** Dev C records; Dev A owns the policy engine.

- **The tainted-session rule is kept.** Once a session has read untrusted content, every later call that is not an explicitly allowed case needs approval, including local `R0` reads. The cost is measured, not hidden: a benign six-call workflow needed five approvals (`tests/security/test_redteam_suite.py`). The rule is the safer default and is not changed for the MVP. Relaxing it (for example allowing local reads while still gating writes, `R4` and open-world sinks) would need a new decision, a change in `policy/engine.py`, and a passing red-team suite.
- **The scripted host gives its first request a 30 s start-up allowance.** Ordinary requests keep the 5 s limit. The first request waits for a freshly spawned server to import its stack, which exceeded 5 s under load and made `tests/unit/test_paperwork_servers.py` fail intermittently. Under six parallel runs the old harness failed 7 to 9 tests per run; with the change all runs passed.

## Cached integrity checks (post-MVP)

**Status:** accepted by the user. **Owner:** Dev C records; the change is in the Dev B ledger and the Dev A vault.

**Problem, measured.** Per-call latency grew linearly with the number of calls already made (about 464 ms for calls 1 to 50, about 3280 ms for calls 251 to 300 on a quiet machine). A profile put about 44% of the time in the ledger re-verifying the whole signed chain on every transaction and about 31% in the vault re-scanning every entity and issued handle on every operation.

**Decision.** Keep both checks, but stop repeating the full scan on every transaction.
- **Ledger.** Each `LedgerStore` remembers the last verified entry (sequence number and hash). A transaction re-verifies that last entry completely (hash and signature), checks that the rows up to it are still contiguous, and verifies only the entries added since, linked to the remembered hash. A full verification of the whole chain still runs when the store is opened, in `cloak verify`, and at least every `FULL_VERIFY_SECONDS` (300 s) while the process runs.
- **Vault.** The authenticated commit record is still read and compared on every operation. The full inventory scan is skipped while all of the following hold: the in-memory commit equals the one last fully verified; SQLite's `PRAGMA data_version`, read from a small monitor connection the session keeps open, is unchanged since then (it moves whenever any other connection commits, so an in-place edit by another process or connection is caught on the next operation); and less than `_FULL_VERIFY_SECONDS` (300 s) has passed. Our own writes re-record the counter after they commit. Opening, rotation, purge, recovery and export keep their full checks.

**What this gives up.** Between full verifications, a process holding the ledger open will not notice an out-of-band edit to an *older* ledger row that leaves the newest entry and the row sequence unchanged, and a process holding the vault open will not notice a change that bypasses SQLite and so does not move `data_version` (a raw edit of the database file, or a commit landing between our own commit and our counter read). Such changes are still caught at the next full verification (at most 300 s later), on the next open, and by `cloak verify`. Ledger appends, deletions, truncation and edits to the newest entry, and any vault change made through another SQLite connection, are caught immediately. `tests/unit/test_integrity_cache.py` pins both the immediate cases and this window. The append-only SQLite triggers, the signed hash chain and the authenticated vault records are unchanged, so this window only matters to an attacker who can already write the database files while the daemon runs.

**Not changed.** Recomputing the issued-handle root on every vault write is inherent to its sorted-order hash and stays O(issued handles). If latency still grows after this change, that term is the remaining cause and needs a data-structure decision of its own.

## Stage 5 decisions (A-07, B-08, B-09, B-10)

**Status:** accepted by the user during Stage 5. **Owner:** Dev C records.

- **B-10 is deferred.** `controlroom/static/` is left as it is and the top-level `frontend/` belongs to another developer, so no UI polish was done. Revisit when the new frontend lands.
- **A-07's injection suite is AgentDojo-style, not AgentDojo.** AgentDojo needs network access and a live model. The suite is a deterministic worst-case agent that obeys every injection, run over this repository's own injections and user tasks against Raw MCP, a static effect-only proxy, and Cloakroom. An approval request counts as a stop. Its figures bound what a model could be talked into and are never compared with published AgentDojo results.
- **DriftWatch had two known gaps, since fixed** (see "DriftWatch description drift" below; the text here is what A-07 found). The high-severity word check runs on the whole new description, so tools whose own description contains a trigger word (`record_payment`, `update_claim_status`, `send_mail`) are quarantined by any description change; and a rewrite that avoids the keyword list is only flagged `LOW_SEVERITY_DRIFT`, which does not block the tool. A fix would keep the previous description (or its token set) and diff only the new content, and decide whether unaccepted drift on R2 to R4 tools should fail closed.
- **B-08 reuses one ledger connection in the daemon path** (`LedgerStore(reuse_connection=True)`, set by `compose_pipeline`); a plain `LedgerStore()` is unchanged. Every commit keeps `synchronous=FULL`, so the `DISPATCHED` fsync invariant is untouched. Relaxing fsync on bookkeeping commits was considered and rejected: it saved under 14 ms per call and changes power-loss behaviour that the process-kill crash test cannot exercise. Opening the ledger retries the transient `disk I/O error` Windows can raise just after a hard kill, for at most about 4 s.
- **B-09 confinement is opt-in and fail-closed.** `servers.yaml` `confinement.mode` is `off` (default) or `required`; there is no best-effort mode. macOS uses `sandbox-exec` and Linux uses `bwrap`; on any other platform, including Windows, `required` refuses to start the server and never runs it unconfined. Network defaults to none; `network: host` exposes the host loopback, including the Control Room, and is an explicit choice. Whether macOS and Linux actually enforce the generated rules is not established by this repository's tests.
- **B-09 anchoring targets an append-only file path.** `cloak daemon --anchor-file` appends signed, hash-chained checkpoints (at start, every interval, and at shutdown); `cloak anchor` writes one; `cloak verify --anchor-file` checks the ledger against them. It catches a swapped or rolled-back ledger and edited, deleted or reordered anchors. It cannot detect the newest anchors being removed from the end of the file, and it does not help against an attacker who holds the signing key, so the file belongs on a separate medium or an append-only share. Git as a target was not built.

## Operator local view: a reveal provider for the Control Room (post-Stage 5)

The Control Room has had a `decloak` endpoint and a `Decloaker` hook since B-05, but the daemon never
passed one, so the local view always said it was unavailable. `cloakroom.pipeline.hooks.PipelineDecloaker`
now backs it, using `VaultEngine.reveal_issued` / `vault.hydrator.restore_issued`: the session-scoped
vault read the hydrator already uses, for one whole handle at a time.

- Only a handle issued to the entry's own session is shown; another session's, a stale one, a `SECRET`
  (refused in the Control Room, in the hook and in the vault read), and text that merely contains a
  handle all give nothing.
- The existing unscoped `restore_local` is unchanged. It deliberately skips exact-canonical values,
  which are most identifiers, so it could not serve this.
- The reveal is operator-only and local; nothing travels to the assistant or the event stream, and the
  Control Room still logs only entry ids.

## DriftWatch description drift (post-Stage 5)

**Status:** accepted by the user. **Owner:** Dev C records; the change is in the Dev A registry (`registry/pinning.py`), the pipeline, and the onboarding wizard.

**Decision.** A tool whose description changes is handled by what the tool can do:
- **A structural change (its schema or binding)** is quarantined, as before, and can only be re-pinned.
- **A high-severity description change** (a trigger word, URL or large expansion among the *added* words) is quarantined and cannot be accepted in place.
- **Any other description change on a tool that writes or sends (R2 to R4, and unbound tools)** blocks the tool until a person accepts it in the Control Room. The tool keeps its status `LOW_SEVERITY_DRIFT`, so the existing accept flow applies.
- **Any other description change on a read-only tool (R0, R1)** is flagged in the Control Room and the tool stays callable.

**How.**
- The pin now stores the previous description (normalised: declared dynamic regions removed, whitespace collapsed) next to its hash. A changed description is judged on the words it *adds*, so a tool whose own description already contains "send" is no longer quarantined by an unrelated edit. `cloak init` writes the text for new pins and backfills it for unchanged older pins (identical hashes prove identical text). A pin without the text still falls back to judging the whole new description.
- `accept_pin` is no longer a placeholder: it accepts exactly the drift last observed for that tool, refuses a high-severity, structural or reverted drift, and writes the new pin to `mcp.lock.json` atomically (a failed write changes nothing).
- The pipeline re-checks tools whose pin is not clean when listing and calling, so an accepted pin takes effect on the next call without a restart.

**What this costs.** Every unaccepted description change on a write tool needs a person, including harmless ones, so a server with a legitimately dynamic description must declare its dynamic pattern in the binding. That is the intended trade.

**What it does not fix.** A rewrite that avoids the trigger-word list is not *detected* as malicious; on a write tool it is blocked only because every unaccepted change is, and on a read-only tool it is flagged but callable. A person reviewing the diff in the Control Room is the control for those.

## Decisions requiring verification

| Item | What remains to be established |
| --- | --- |
| Host compatibility | Protocol revision, content types, placeholder rendering and tool-call timeout |
| Tool annotations | Availability and accuracy of annotations in the downstream servers |
| Name recognition | Recall on Indian names in the synthetic corpus |
| Catalog lifecycle | Persistence and refresh behaviour |
| Privacy configuration | Restrictions on disabling identifier masking |
| Approval execution | Replay protection, concurrent decisions and recovery behaviour |
| Vault rotation | Resolution of old placeholders and keychain failure behaviour |
| Related work | Actual behaviour of competing gateways, which have not yet been tested |

The earlier design mentioned `ttlMs` and `cacheScope`. These fields were not confirmed and are not part of the interface. No protocol compatibility or performance claim depends on them.

The evaluation methods are described in [TESTING.md](TESTING.md). Security assumptions and residual risks are recorded in [THREAT_MODEL.md](THREAT_MODEL.md).
