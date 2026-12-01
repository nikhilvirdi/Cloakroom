# Dev A Task Status

**Developer:** Dev A  
**Track:** Trust, Privacy, Policy & Discovery

## Current Tasks

### Stage 1: Core Foundations

#### A-01: Privacy Pipeline Freeze
**Status:** COMPLETE - READY FOR PR  
**Branch:** `feature/dev-a/a01-privacy-pipeline-freeze`  
**Description:** Harden cloak pipeline with literal-token escaping and multimodal filter

**Completed Work:**
- ✅ Created Hypothesis property tests in `tests/unit/test_cloak_v2.py` (20 tests passing)
- ✅ Implemented `src/cloakroom/cloak/escaping.py` with:
  - `escape_literal_handles()`: Neutralize attacker-planted [TYPE_N] tokens
  - `neutralize_untrusted_markdown()`: Strip/escape markdown images and external URLs for UNTRUSTED integrity
  - `normalize_control_characters()`: Strip ASCII control chars before data: URI checks
  - `escape_for_safe_display()`: HTML-safe plain-text escaping for Control Room preview
- ✅ Enhanced `src/cloakroom/cloak/content_filter.py` with:
  - NFKC normalization before data: URI validation
  - ASCII control character stripping (tab, LF, CR)
  - Multi-form data: URI checks (original + normalized + control-stripped)
  - Split data: URI defense across normalization boundaries
- ✅ Added `CloakEngine.escape_untrusted_text()` public API for gateway integration (B-04)
- ✅ Authored `docs/LIMITS.md` with 15 comprehensive sections
- ✅ All existing tests pass (8/8 pipeline + 20/20 new tests)
- ✅ Ruff format, mypy, lint-imports all pass

**Key Design Decisions:**
1. **Escaping Integration**: Gateway (B-04) must call `engine.escape_untrusted_text()` on UNTRUSTED results
2. **Plan/Commit Deferred**: Full atomicity deferred to A-02 (Vault v2.1 transactions)
3. **Content Policy**: Default withhold_non_text already enforced via content_filter

#### A-02: Vault v2.1 Envelope Encryption
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Upgrade vault with envelope encryption and session-bound handles

### Stage 2: Policy & Registry

#### A-03: Tool Bindings Registry & DriftWatch
**Status:** SYNCHRONIZED - READY FOR PR  
**Branch:** `feature/dev-a/a03-registry-pinning` (rebased onto integration@701d75d)  
**Description:** Implement registry with two-tier pinning

**Completed Work:**
- ✅ Created `src/cloakroom/registry/` package with:
  - `bindings.py` (91 LOC): BindingsLoader with fail-closed defaults (R4+OPEN_WORLD+withhold_non_text), server hint merging that only tightens classification, enum coercion for YAML
  - `pinning.py` (90 LOC): PinningEngine with two-tier hashing (structural + description), high-severity mutation detection, dynamic pattern exemptions
  - `engine.py` (37 LOC): Registry implementing RegistryPort protocol
- ✅ Created `tests/unit/test_registry.py` (530+ LOC, 14 tests covering):
  - Fail-closed defaults for unbound tools
  - Curated binding overrides
  - Server hint merging (readOnlyHint, destructiveHint, openWorldHint)
  - Spoofed hint rejection (cannot weaken curated bindings)
  - Structural drift detection (immediate quarantine)
  - High-severity semantic mutations (URLs, secrets, imperatives)
  - Low-severity drift (review workflow)
  - Dynamic description pattern exemptions
  - accept_pin validation and versioning
- ✅ All 593 total tests passing (14 new registry tests)
- ✅ Ruff, mypy, lint-imports all pass

**Integration Synchronization:**
- Rebased from base commit `2266923` to latest integration `701d75d`
- No conflicts detected (Dev C's changes were frontend, tests, and ledger store only)
- Minor linting fix applied (Yoda condition in test assertion)

**Key Design Decisions:**
1. **Fail-Closed Security**: Unbound tools default to R4 + OPEN_WORLD + withhold_non_text
2. **Hint Merging**: Server hints only tighten, never weaken curated classifications
3. **Two-Tier Pinning**: Structural hash (schema+binding) → immediate quarantine; description hash → severity-based review
4. **High-Severity Patterns**: Imperatives, URLs, secrets, exfiltration verbs trigger quarantine

#### A-04: Pure Policy Engine & Taint Tracking
**Status:** SYNCHRONIZED - READY FOR PR  
**Branch:** `feature/dev-a/a04-policy-taint-egress` (rebased onto integration@701d75d)  
**Description:** Implement deterministic policy evaluator with taint tracking

**Completed Work:**
- ✅ Created `src/cloakroom/policy/` package with:
  - `egress.py` (63 LOC): Destination extraction via JSONPath, IDNA/punycode normalization, homoglyph detection (mixed-script spoofing), unknown domain flagging
  - `taint.py` (33 LOC): Per-session TaintTracker with user-only dismiss/reset, TTL-checked declassification grants, tx_begin never resets taint
  - `engine.py` (31 LOC): Pure PolicyEngine implementing PolicyPort with zero I/O, enforcing complete v2.1 policy matrix
- ✅ Created `tests/unit/test_policy.py` (620+ LOC, 40 tests covering):
  - Egress extraction (single/nested/list destinations, IDNA normalization, homoglyph detection)
  - Taint tracking (add/dismiss sources, user confirmation guards, declassification grants)
  - Policy matrix (all 7 rules + edge cases): R4 approval, CONFIDENTIAL→OPEN_WORLD hard deny, CONFIDENTIAL+UNTRUSTED→external hard deny, UNTRUSTED→R2/R3 approval, R0/R2 LOCAL_CLOSED allow, R1 untrusted read, R3 approval, default fallback
- ✅ All 619 total tests passing (40 new policy tests)
- ✅ 95% branch coverage on policy/engine.py (31 statements, 24 branches)
- ✅ Ruff, mypy clean

**Integration Synchronization:**
- Rebased from base commit `2266923` to latest integration `701d75d`
- No conflicts detected (Dev C's changes were frontend, tests, and ledger store only)
- Type annotations and linting fixes applied (mypy var annotations, Cyrillic character in comment)

**Key Design Decisions:**
1. **Pure Policy Engine**: Zero I/O, side-effect-free decide() - all state changes are caller responsibility
2. **Fail-Secure Matrix**: CONFIDENTIAL data never reaches OPEN_WORLD sinks, untrusted taint blocks reversible writes unless sandboxed
3. **Homoglyph Detection**: Unicode script analysis flags mixed Cyrillic/Latin spoofing attempts
4. **User-Only Taint Control**: dismiss_source and reset_clean_context require explicit user_confirmed=True to prevent accidental API misuse

### Stage 3: Discovery

#### A-05: Zero-Torch BM25 Discovery
**Status:** PR READY  
**Branch:** feature/dev-a/a05-bm25-discovery  
**Description:** Implement hybrid retrieval with rank-bm25

Notes for the integration owner (C-03) and Dev C:
- Wiring: build `Catalog.build(tools_by_server, registry=..., excluded=<quarantined (server, tool) pairs>, relations=<servers.yaml relations>)`, wrap it in `MetaToolFacade`, and route host calls through `MetaToolFacade.dispatch(name, arguments, native)` where `native` is the pipeline's own call path. Use the façade only when `facade.active` (catalog larger than 20 tools); otherwise keep native passthrough. `tool_definitions()` returns the five host-visible tools.
- Call `facade.validate_restored(tool_id, hydrated_arguments)` after restoration and before dispatch; it checks the ORIGINAL schema and returns locations and failed keywords only, never values. The pipeline needs a hook for this.
- Dependency request for Dev C: `jsonschema` is used for that validation. It is only present because `mcp` requires it; please declare `jsonschema` in `pyproject.toml` and add `types-jsonschema` to the dev group (the imports carry narrow `type: ignore[import-untyped]` until then). Approved with the coordinator.
- Descriptions and schemas are downstream text: the catalog flattens control characters and caps descriptions at 500 characters, but cards and discovery results should still pass through the pipeline's escape and cloak stage.
- Differences from older docs: the plan makes discovery BM25 only (no embeddings, no torch), so look-alike notes use lexical overlap instead of embedding similarity. `inspect_status` takes `id` (as the pipeline's meta-tool does); INTERFACE.md still says `approval_id`.
- Quarantined tools are never indexed; an unbound tool of a known server is labelled with the registry's fail-closed class (irreversible), and a server the registry does not know is labelled approval_required.
- Verified without B-06: the real-schema test uses only the documents server available on integration.

### Stage 4: Red-Team & Evaluation

#### A-06: Adaptive Red-Team & Privacy Eval
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Implement red-team suite and privacy benchmarks

### Stage 5: Post-MVP

#### A-07: Full AgentDojo & Pinning Eval
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Complete evaluation suite

---

**Last Updated:** 2026-12-01 (synchronized with integration@701d75d)
