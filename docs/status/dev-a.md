# Dev A Task Status

**Developer:** Dev A  
**Track:** Trust, Privacy, Policy & Discovery

## Current Tasks

### Stage 1: Core Foundations

#### A-01: Privacy Pipeline Freeze
**Status:** IN PROGRESS  
**Branch:** `feature/dev-a/a01-privacy-pipeline-freeze`  
**Description:** Harden cloak pipeline with literal-token escaping and multimodal filter

**Progress:**
- ✅ Created Hypothesis property tests in `tests/unit/test_cloak_v2.py`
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
- ✅ Authored `docs/LIMITS.md` with 15 sections covering:
  - Pseudonymization vs. anonymization limits
  - Exact-match detection boundaries
  - Split/obfuscated data URI protections
  - Literal handle escaping guarantees
  - Markdown/URL neutralization
  - Multimodal content policy
  - Plan/commit atomicity
  - Free-text NER limits
  - Homoglyph detection gaps
  - Resource budgets
  - Known non-goals and complementary controls
- ✅ All existing cloak tests pass (8/8 in test_cloak_pipeline.py)
- ✅ New property tests pass (4/4 in TestLiteralHandleEscaping)
- ✅ Ruff format, mypy type checks pass
- ⏳ TODO: Refactor engine.py to plan/commit pattern (zero vault mutation on withhold)
- ⏳ TODO: Integrate escaping into engine cloaking flow
- ⏳ TODO: Add multimodal ToolBinding.content_policy enforcement
- ⏳ TODO: Run full unit/security test suite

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
