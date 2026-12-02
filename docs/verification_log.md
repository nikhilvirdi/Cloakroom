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

## Gate 3 Host Verification (C-03)

**Status:** NOT STARTED

### Verification Task 1: Medical Bill Workflow
- **Requirement:** 4-minute workflow passes 3 consecutive runs
- **Status:** —
- **Evidence:** —

### Verification Task 2: Architectural Compliance
- **Requirement:** Zero torch/sentence-transformers in uv.lock
- **Status:** —
- **Evidence:** —

### Verification Task 3: Host Wait Profile Empirical Tuning
- **Requirement:** Measure actual approval latency distribution
- **Status:** —
- **Evidence:** —

### Verification Task 4: Handle Format Finalization
- **Requirement:** Confirm `[ACCT_1#k3f]` vs. `[ACCT_1]`
- **Status:** —
- **Evidence:** —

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
- Verified wHACKiest hook demo
