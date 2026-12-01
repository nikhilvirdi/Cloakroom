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
**Status:** COMPLETE - READY FOR PR  
**Branch:** `feature/dev-a/a03-registry-pinning`  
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
- ✅ All 14 registry tests passing + 586 total tests passing
- ✅ Ruff, mypy, lint-imports all pass

**Key Design Decisions:**
1. **Fail-Closed Security**: Unbound tools default to R4 + OPEN_WORLD + withhold_non_text
2. **Hint Merging**: Server hints only tighten, never weaken curated classifications
3. **Two-Tier Pinning**: Structural hash (schema+binding) → immediate quarantine; description hash → severity-based review
4. **High-Severity Patterns**: Imperatives, URLs, secrets, exfiltration verbs trigger quarantine

#### A-04: Pure Policy Engine
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Implement deterministic policy evaluator with taint tracking

### Stage 3: Discovery

#### A-05: Zero-Torch BM25 Discovery
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Implement hybrid retrieval with rank-bm25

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

**Last Updated:** [Date of C-00 integration]
