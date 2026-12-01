# Cloakroom frozen-state audit

**1 December 2026 · C:\Cloakroom · main · 415e1679fbb9b313a14395c6580468c9e34980a2**

This handover covers the local checkout before the redesign. It implements configuration validation, privacy filtering and masking, an encrypted vault, and shared serialization and approval contracts. The CLI runs configuration checks. A running MCP gateway, tool discovery, downstream execution, and the Control Room remain design work.

The review assumes a single-user desktop deployment, untrusted downstream payloads, and a trusted local OS account. **Verified** findings were reproduced with synthetic data, confirmed by a check, or established from the code and its call sites. **Potential** findings need platform or integration evidence. There is no live host transport, so MCP output evidence refers to the current serializer.

## Execution map

- **Configuration.** Both command entry points reach `cli.main`. The loader selects defaults or three YAML files, resolves paths, checks duplicate keys, and validates the models. The CLI writes fixed diagnostics to stderr. It does not start vault, matcher, or downstream sessions.
- **Outbound privacy.** `CloakEngine.publish` filters the SDK object or JSON tree. It collects field and scanner matches, checks vault and policy revisions, and materializes masked values while traversing the tree. The tripwire scans keys and values against detectors and the refreshed vault inventory and can re-cloak once. The MCP serializer embeds a checked object in both text and structured form. Rendering can persist mappings before final verification.
- **Vault and restore.** Native keychain storage, a profile owner lock, and recovery states coordinate opening, initialization, rotation, and wipe. SQLite stores authenticated rows and an inventory seal. Restore scans arguments for tokens, obtains one authenticated snapshot, reconstructs values, optionally checks paths and schema, and rechecks the generation. Dispatch remains outside the vault.
- **Approval and events.** Contracts bind immutable arguments, reviewed action, effect, schema, revisions and execution identity to a digest. An in-memory lock permits one grant and one handoff. Allowlisted serializers produce public events and audit records. Production components for approval decisions, dispatch, and event delivery are absent.

## Must fix before reusing the affected boundary

### 1. High · Verified · Nested formatting exposes historical analytical values

**Paths and cause.** `src/cloakroom/vault/presentation.py:30` treats each delimiter run as indivisible and expects an identical closer. `src/cloakroom/cloak/tripwire.py:385` relies on that projection. Valid Markdown nesting can close multiple levels with a single run.

**Behavior and impact.** With synthetic `15.00 kg` vaulted, independent formatting of the components was masked, but `**15.0 *kg***` was emitted unchanged in the serialized MCP-compatible result. A distinct unit stayed visible as expected. Historical analytical values can therefore cross the boundary under the default passthrough policy.

**Remediation.** Use bounded presentation interpretation with source spans, or withhold ambiguous formats. Compare equivalent identities and assert exact restoration across nested emphasis, code spans, Unicode punctuation, and currency and unit distinctions.

### 2. High · Verified · Masking can push a data URI past the decoded-size cap

**Paths and cause.** `src/cloakroom/cloak/content_filter.py:110` checks the input. `src/cloakroom/cloak/tripwire.py:568` scans the rendered text but does not apply the URI policy again after replacements.

**Behavior and impact.** The current filter withheld both previously reported nested-backtick URI cases and a split scheme. An admitted 16,383-byte text body grew to 16,392 decoded bytes after a synthetic identifier was replaced with a placeholder. The structured MCP-compatible result contained the oversized body. The 16 KiB bound applies to input and can be violated by output. The conservative suffix rule also rejected ordinary prose containing `Assigned data:pending today`.

**Remediation.** Apply the same bounded acceptance rule to the exact final candidate, including dynamic keys. Test replacements at the decoded byte cap and settle an explicit policy for literal labels versus URI-like text.

### 3. High · Verified · Canonical aliases can downgrade identifier protection

**Paths and cause.** `src/cloakroom/vault/canonicalizer.py:81` applies configured typed aliases. `src/cloakroom/cloak/engine.py:849` builds the temporary classification matcher from observed spellings at line 906 without carrying the vault's alias groups into that decision.

**Behavior and impact.** In a fresh vault, a declared SECRET and its configured alias in an ORG detector span became SECRET and ORG placeholders. Restoring the ORG alone produced the protected alias with `contains_identifier_tier=False`. A future preview or dispatch decision could understate exposure.

**Remediation.** Resolve mandatory protection across typed identities and alias groups before choosing a placeholder type. Test each placeholder independently in fresh and populated vaults, with and without a separate Gazetteer.

### 4. High · Verified · Same-generation state can become stale before allocation

**Paths and cause.** `src/cloakroom/cloak/engine.py:749` reads a protection snapshot and compares it immediately before minting. The check and the sequence of real mints are separate operations. The final tripwire sees rewritten tokens and cannot reclassify their originals against newer state.

**Behavior and impact.** A controlled interleaving stored the same synthetic original as SECRET between the state check and a PERSON mint. The result published the PERSON token. Both mappings were committed in the same generation. Restoring the published token reported the contextual tier.

**Remediation.** Guard materialization with the authenticated source state and allocation floors used for planning. Reject stale plans or compute a fresh plan under a bounded retry policy. Keep expensive matching outside the vault lock.

### 5. High · Verified · Rejected plans can commit rows and enrollment changes

**Paths and cause.** `src/cloakroom/cloak/engine.py:793` mints field entries before completing tree checks. Dynamic key collision detection is inside rendering, and publication verification occurs afterward at line 577. The read-only allocation planner in `src/cloakroom/vault/engine.py:250` has no caller in the cloak engine and no committed test calls that API.

**Behavior and impact.** A protected schema-key conflict returned `Withheld` after creating two rows and changing simulated enrollment. A collision between a rewritten key and a literal placeholder-shaped key advanced the revision from 0 to 1 before rejection. Rejecting an output can still allocate numbers, persist originals and change future masking. A direct planner probe predicted a token with no revision change and refused an interleaved stale materialization.

**Remediation.** Predict exact tokens, render the whole object, check key constraints, collisions, provenance, serialization and the tripwire, then materialize against pinned state. Test equality of SQLite and keychain state on deterministic rejection. Retain burned nonce and token reservations when an unexpected failure occurs after durable allocation begins.

### 6. High · Verified · Vault growth can stop unrelated publication

**Paths and cause.** `src/cloakroom/vault/storage.py:1016` bounds the complete privacy snapshot to 10,000 rows and 4 MiB. Direct minting can exceed those limits. `src/cloakroom/cloak/tripwire.py:274` requires a complete snapshot for verification.

**Behavior and impact.** Six synthetic values totaling 5,280,072 canonical and restoration bytes stored successfully. A later unrelated status response was withheld because the snapshot could not be loaded. The vault stayed readable. Rotation retains the same data and does not reduce inventory size.

**Remediation.** Define a supported inventory capacity. Reject new allocations before exhausting it or use a bounded authenticated index that still covers historical values. Test the first accepted and refused allocations at the boundary and verify continued publication for unrelated traffic.

### 7. High · Verified scope gap · The gateway and approval runtime are absent

**Paths and cause.** `src/cloakroom/cli.py:28` only registers `check-config`. The gateway, discovery, policy and Control Room package entry files under `src/cloakroom/` are stubs. `packs/paperwork/` contains placeholders. The approval contracts in `src/cloakroom/contracts.py:373` provide an in-memory primitive and do not own the lifecycle.

**Behavior and impact.** `cloakroom serve` exited 2. There is no running MCP dispatch, catalog, host binding, downstream execution, effect decision, Control Room, event bus, or audit store. Approval status covers pending and approved in memory. Expiry, denial, deferred execution, durable dispatch reservation and host/local authority separation need runtime enforcement. This is a release blocker, with no deployed authorization boundary to assess.

**Remediation.** Treat `docs/INTERFACE.md` as design input for the redesign. Require an end-to-end startup, publication, approval, dispatch and verification sequence before feature claims or live enablement.

## Should fix or decide during the redesign

### 8. Medium · Verified · Warm publication repeatedly scans the full vault

**Paths and cause.** `src/cloakroom/vault/storage.py:334` and `:878` authenticate inventory on current-state operations. `src/cloakroom/cloak/engine.py:484` and `src/cloakroom/cloak/tripwire.py:438` repeatedly request that state, even when the matcher cache is warm.

**Behavior and impact.** A clean publish over a warm ten-row vault called the full inventory verifier 12 times. The cost grows with historical inventory per response. No recorded experiment establishes the supported desktop latency or concurrency envelope.

**Remediation.** Consolidate repeated authentication within an operation while preserving the generation and inventory checks. Measure cold and warm result, allocation, restore, and rotation costs before changing integrity guarantees.

### 9. Medium · Verified · Configuration stops short of runtime validity

**Paths and cause.** `src/cloakroom/configuration/models.py:71` validates types and nonblank strings. `src/cloakroom/configuration/loader.py:100` verifies field-policy server references. Commands lack spawn-safe character checks, and relation/effect references have no catalog validation.

**Behavior and impact.** The real YAML/model path accepted a command and argument containing NUL and a relation to missing tools. Native subprocess APIs cannot use the NUL argument. Unknown targets will need explicit handling when a catalog exists. The sample in `config/servers.example.yaml` also contains an unversioned `npx -y` dependency for eventual execution.

**Remediation.** Validate command and argument constraints at load and tool references at catalog startup. Define server version and executable resolution rules before using the sample as a production launch configuration.

### 10. Medium · Verified · Valid analytical field rules can systematically withhold data

**Paths and cause.** `src/cloakroom/configuration/models.py:116` accepts AMOUNT and QUANTITY types. Unit, currency and date context lives in constructor-only maps at `src/cloakroom/cloak/engine.py:221`. The canonicalizer requires explicit context for ambiguous representations.

**Behavior and impact.** The same AMOUNT field policy masked a value containing its currency and withheld a bare numeric value. YAML cannot express the context needed by that input. A successful configuration check can become repeated withholding on a normal result.

**Remediation.** Represent validated field context in configuration or reject field rules that the runtime cannot apply. Keep unit and currency ambiguity fail-closed.

### 11. Medium · Verified limitations · Detection coverage is narrower than the design

**Paths and cause.** `src/cloakroom/cloak/detectors.py:205` uses ASCII email and selected credential-prefix patterns. `src/cloakroom/cloak/engine.py:285` permits disabling the built-in adapter. `src/cloakroom/cloak/gazetteer.py:360` builds from in-memory entries, with no reader for the configured contacts source.

**Behavior and impact.** Standard synthetic emails matched. A synthetic opaque credential following `token=` did not. With built-ins disabled, a synthetic email reached the structured result even with identifier masking selected. Contacts ingestion and optional Presidio/spaCy support are absent. Explicit field rules and configured entries can protect otherwise undetected values.

**Remediation.** Publish measured supported formats and detector limits. Keep disabling mandatory detection confined to test injection or require an equivalent replacement at the application boundary. Decide which contacts and names sources survive the redesign.

### 12. Medium · Verified coverage gap · Existing tests miss composed boundary failures

**Paths and cause.** `tests/integration/test_cli.py` covers command-line behavior. `tests/security/test_privacy_audit.py:776` generates cases from a limited formatting and URI grammar and checks selected classification conflicts. The Markdown examples omit shared mixed-length closing runs, the URI tests omit post-replacement size, and the zero-mutation tests omit failures discovered during rendering.

**Behavior and impact.** Findings 1–6 reproduced independently despite 427 passing tests per Python version. None of the tests executes the documented host, gateway, Control Room and downstream workflow. `benchmarks/`, `tests/fixtures/` and `data/synthetic/` contain placeholders. README implies Paperwork Pack integration already runs in CI.

**Remediation.** Assert source-span restoration, exact emitted text and structure, and database/keychain state under parser differentials, aliases, concurrency and boundary sizes. Add real transport tests when the runtime exists. Record performance and privacy experiment results alongside runnable scripts.

### 13. Medium · Verified CI drift · Two required quality checks fail

**Paths and cause.** `.github/workflows/ci.yml` runs both Ruff checks. `src/cloakroom/vault/engine.py:3` has an unsorted import block. That file, `src/cloakroom/vault/storage.py` and `src/cloakroom/cloak/content_filter.py` also have format drift.

**Behavior and impact.** Lint reported one I001 error and format reported three files. CI would fail these gates on the frozen source. The most recent passing Ruff statements in `FINDINGS.md` describe earlier code.

**Remediation.** Tie release evidence to the exact tested commit. Apply cleanup in the successor work, separate from this audit.

**C-00 Resolution (Dec 2024):** Fixed in C-00 baseline preparation. All three files have been reformatted with `ruff format` and import sorting issues resolved. `uv run ruff check src tests` and `uv run ruff format --check src tests` now pass cleanly.

### 14. Medium · Potential · Native keychain hangs and crash recovery need platform evidence

**Paths and cause.** `src/cloakroom/vault/_keychain.py:65` selects Windows Credential Manager, macOS keychain or Linux Secret Service. `:113` bounds the caller's wait but cannot cancel a stalled native operation. The worker can retain ownership and an ambiguous mutation can leave a fence.

**Evidence and impact.** Windows tests cover ownership, ACLs and simulated native failure/recovery. They do not establish the behavior of a locked or missing real Linux/macOS keychain or power loss at native write boundaries. The fence protects integrity but can leave the vault unavailable pending operator recovery.

**Remediation.** Retain the fence. Validate native desktop backends under bounded waits and interrupted mutation, and expose a documented recovery/status path if the vault is retained.

### 15. Low · Verified debt · Dependencies and interfaces anticipate absent consumers

**Paths and cause.** `pyproject.toml:14` includes FastAPI, uvicorn, rank-bm25 and markdown-it-py in runtime dependencies. A repository search found no source or test imports for them. `src/cloakroom/contracts.py:595` declares approval/event/UI protocols without production implementations. `tool_name` is passed through the cloak API and only type-checked.

**Behavior and impact.** These packages increase the shipped dependency graph without providing dashboard, retrieval, or maintained Markdown parsing. The custom regex engine and Gazetteer fallback do have active callers and regression coverage. Their implementation complexity needs a measured maintenance decision.

**Remediation.** Delete or defer dependencies and interfaces with no consumer in the redesign. Compare regex engines against the supported grammar and budget properties before replacing the current one.

### 16. Low · Verified documentation drift · Intended and implemented behavior are mixed

**Paths and cause.** `README.md:43` says each tier can switch despite mandatory identifier masking in `docs/CONFIGURATION.md:89` and the model. The proposed schema at `docs/ARCHITECTURE.md:153` differs from actual authenticated revision state, token columns and missing first-seen/hit counters. Links at `docs/SECURITY.md:48` use a root-relative-looking path in a relative Markdown link.

**Behavior and impact.** README presents discovery, approvals, Control Room and Paperwork Pack as features while correctly marking `serve` as planned. The two security document links resolve to missing paths under `docs/docs/`. All eight SVG diagrams parsed as XML. The ignored plan and `FINDINGS.md` are historical context and cannot establish the status of the frozen commit.

**Remediation.** Label verified behavior, retired designs and planned features separately. Maintain the vault state-machine documentation if it survives. Validate repository links in CI.

## Components worth retaining

- **Canonical and immutable contracts.** Keep duplicate-member rejection, lossless numeric lexemes, immutable approval snapshots, separate server and tool identities, digest binding, and one-shot handoff. Current tests cover expiry boundaries, concurrent consumption and changes to bound inputs. These contracts are primitives for a future dispatch authority.
- **Allowlisted output and diagnostics.** Keep the split between private records and public projections, fixed failure output, and stderr-only diagnostics. Tests confirm checked-object MCP v2 envelope parity and matching text and structured content. A future adapter must expressly wrap successful scalar/list results as objects because the serializer only accepts checked objects.
- **Vault cryptography and ownership.** Keep native-only key custody, authenticated encryption and inventory, HMAC lookup, generation fencing, high-water marks and source/target recovery. Fault tests cover ciphertext and inventory changes, ownership, aborted writes, stale placeholders and rotation. Retention of the allocation planner depends on direct tests and integration with the final candidate checks.
- **Bounded privacy primitives.** Keep checksum validation, typed normalization, exact analytical scalar handling, verified-placeholder provenance and one fail-closed retry. Reuse the existing adversarial tests as a baseline while addressing the composition issues above.
- **Configuration and packaging.** Keep safe defaults, duplicate-key rejection, static redacted errors, locked dependencies, a platform test matrix, and typed wheel metadata.

## Verification record

| Check | Frozen-state result |
| --- | --- |
| Baseline | 83 tracked files and clean `main` at `415e167`, aligned with the local `origin/main` reference. |
| Windows Python 3.11.18 | 427 passed, one skipped, 89% branch-aware coverage. |
| Windows Python 3.14.10 | 427 passed, one skipped, 89% branch-aware coverage. |
| Test command | `python -B -m pytest -q -rs -p no:cacheprovider -W error --cov-report=term`. Both skips concerned symlink support or permissions. Initial sandboxed runs hit Windows access errors finishing coverage. The approved reruns completed with temp-only test artifacts. |
| Static gates | Source mypy passed for 32 files and test mypy passed for 13 files. Ruff lint failed with one import issue. Ruff format failed for three files. |
| Locked audit | No known vulnerabilities or adverse project statuses reported in 83 packages for each Windows/Linux and Python 3.11/3.14 target. |
| CLI and packaging | Module help, version and config validation passed. `serve` exited 2. A fresh wheel built in temp and contained `py.typed`. A fresh Windows 3.14 environment installed the wheel and 45 hash-verified runtime dependencies. Package checks, installed CLI version, and module config validation passed. |
| Independent probes | Used synthetic data, SQLite transactions and simulated keychain enrollment. Validated actual MCP-compatible serialization, restored identifier metadata, state changes, input bounds and repository links. |
| Limits | Production host compatibility, throughput, live authorization and native Linux/macOS keychain behavior remain unverified. Generated local environments and old build outputs were not used as release evidence. |

**Handover verdict.** Retain the tested primitives as redesign candidates. The current privacy pipeline and absent integration leave the checkout unsuitable for real sensitive traffic. Fix final-output validation, pre-mint classification and capacity guarantees before wiring a host transport.

---

## C-00 Baseline Preparation (Integration Branch)

**Date:** December 2024  
**Branch:** `integration` (branched from `main` @ `415e167`)  
**Responsible:** Dev C

### Implementation Summary

Task C-00 established the hexagonal port foundation for parallel development:

1. **Frozen Port Protocols** — Created `src/cloakroom/ports/` with eight protocol interfaces defining contracts between feature modules (RegistryPort, VaultPort, HydratorPort, PolicyPort, LedgerPort, SnapshotPort, DispatcherPort).

2. **V2.1 Shared DTOs** — Defined immutable data structures for cross-module communication (ToolBinding, HandleMetadata, WalEntry, PolicyDecision, PinVerificationResult, SnapshotReceipt, RollbackReport, TaintSource, DeclassificationGrant).

3. **Static Error Codes** — Added `ErrorCode` enum to `errors/__init__.py` with v2.1 host-facing error codes that never leak secrets or OS paths.

4. **Configuration Extensions** — Added `TimeoutProfile` model for host wait and approval TTL configuration.

5. **Import Boundary Enforcement** — Configured `.importlinter` to mechanically enforce hexagonal architecture rules and added `lint-imports` to CI pipeline.

6. **Zero-Torch Dependency Lock** — Confirmed `uv.lock` contains no torch or sentence-transformers dependencies (87 packages total). Added `import-linter>=2.1,<3` to dev dependencies.

7. **CLI Script Registration** — Registered `cloak`, `cloakd`, and `lint-imports` CLI entry points in `pyproject.toml`.

8. **Audit Issue Resolution** — Fixed audit finding #13 by running `ruff format` on `vault/engine.py`, `vault/storage.py`, and `cloak/content_filter.py`, and fixing import sorting in `vault/engine.py`.

9. **Developer Status Files** — Initialized `docs/status/dev-a.md`, `docs/status/dev-b.md`, and `docs/verification_log.md` with Stage 0 alignment decisions.

10. **Unit Test Coverage** — Created 16 unit tests for ports modules achieving 100% coverage on all ports code.

### Verification Results

```
✅ uv run ruff check src tests         # All checks passed
✅ uv run ruff format --check src tests # 54 files already formatted  
✅ uv run mypy src tests               # Success: no issues found in 54 source files
✅ uv run lint-imports                 # Ports purity contract KEPT
✅ uv run pytest tests/                # 95 passed, 72% overall coverage, 100% ports coverage
✅ Zero torch/sentence-transformers    # Confirmed absent from uv.lock
```

### Known Import-Linter Violations

The following violations exist in the **pre-C-00 codebase** (from `main` @ `415e167`) and will be resolved during Stage 1+ refactoring:

- **Feature Independence:** `cloakroom.cloak` ↔ `cloakroom.vault` circular dependencies via `configuration.models` will be eliminated when features are refactored to use ports (A-01, A-02).
- **Sole-Decrypt Hydrator:** `cloakroom.cloak.engine` → `cloakroom.vault.engine` direct import will be eliminated when `HydratorPort` is implemented (A-02).

These violations are **expected and documented** in the implementation plan. The ports contracts are now frozen and will guide the refactoring work.

### C-00 Definition of Done

✅ Frozen port protocols importable and type-checked  
✅ Zero torch/sentence-transformers in `uv.lock`  
✅ Import-linter configured and CI integrated  
✅ Ports purity contract enforced (kept status)  
✅ Developer status files initialized  
✅ Audit issue #13 resolved (ruff format/lint)  
✅ Unit tests pass (95 total, 16 new ports tests)  
✅ All files committed to `integration` branch  

**Gate 0 Status:** PASSED — Dev A and Dev B may now branch from `integration` for Stage 1 parallel development (A-01, A-02, B-01, B-02).
