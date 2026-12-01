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

#### A-04: Pure Policy Engine & Taint Tracking
**Status:** COMPLETE - READY FOR PR  
**Branch:** `feature/dev-a/a04-policy-taint-egress`  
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
- ✅ All 612 total tests passing (40 new policy tests + 586 existing + 12 from A-03)
- ✅ 95% branch coverage on policy/engine.py (31 statements, 24 branches)
- ✅ Ruff, mypy clean

**Key Design Decisions:**
1. **Pure Policy Engine**: Zero I/O, side-effect-free decide() - all state changes are caller responsibility
2. **Fail-Secure Matrix**: CONFIDENTIAL data never reaches OPEN_WORLD sinks, untrusted taint blocks reversible writes unless sandboxed
3. **Homoglyph Detection**: Unicode script analysis flags mixed Cyrillic/Latin spoofing attempts
4. **User-Only Taint Control**: dismiss_source and reset_clean_context require explicit user_confirmed=True to prevent accidental API misuse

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
