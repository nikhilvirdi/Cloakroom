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
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Implement registry with two-tier pinning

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
