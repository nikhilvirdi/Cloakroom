# CloakKernel — Parallel Implementation Plan & Git Workflow Guide

**Document Role:** Step-by-step operational playbook for the three-developer team (Dev A, Dev B, Dev C) from `main` (`415e167`) through Core MVP (`v0.2.0-mvp`) and Production Baseline (`v1.0.0`).  
**Companion Roadmap:** See `roadmap.md` for phase objectives, architectural reconciliations against legacy artifacts, and high-level release gates.

---

## 1. Team Responsibilities & Role Separation

| Developer | Primary Role | Exclusive Functional Domain | Hard Boundaries |
| :--- | :--- | :--- | :--- |
| **Dev A** | Feature Developer — **Trust, Privacy, Policy & Discovery Track** | Owns `vault/`, `cloak/`, `registry/`, `policy/`, `discovery/`, `docs/LIMITS.md`, `benchmarks/eval_security_privacy.py`, and assigned unit/security tests. | Never modifies Dev B's directories or Dev C's shared contracts, pipeline wiring, CLI router, or dependency manifests. |
| **Dev B** | Feature Developer — **Durability, Runtime, Control Room & Harness Track** | Owns `ledger/`, `snapshots/`, `gateway/`, `controlroom/`, `onboarding/`, `replay/`, `packs/paperwork/`, `data/synthetic/`, `tests/harness/`, `benchmarks/eval_transactions_latency.py`, and assigned unit tests. | Never modifies Dev A's directories or Dev C's shared contracts, pipeline wiring, CLI router, or dependency manifests. |
| **Dev C** | **Integration Owner & Shared Contracts Custodian** | Owns `ports/`, `pipeline/` composition root, `cli.py`/`__main__.py`, `pyproject.toml`/`uv.lock`/`.importlinter`/CI, shared `configuration/`/`errors/`/`observability/`/`canonical.py`/`serialization.py`/`contracts.py`, `config/`, `tests/integration/`, `benchmarks/results/`, `docs/verification_log.md`, and `progress.md`. Reviews PRs, merges sequentially into `integration`, runs compounding integration tests, and manages releases to `main`. | Does **not** build parallel feature subsystems; keeps code changes strictly to frozen port interfaces, thin composition wiring, CLI routing, and compounding integration tests. |

> **Structural Red-Team Independence:** CloakKernel v2.1 requires the demo prompt-injection payload in `inbox` to be authored independently of the policy-engine author. Assigning `policy/` to Dev A and `packs/paperwork/inbox/` + `data/synthetic/` to Dev B enforces this separation by construction.

---

## 2. Stage 0 Pre-Flight Alignment Decisions

Before parallel branching begins, Dev C conducts a short alignment lock during Task `C-00` and records the outcomes in `docs/verification_log.md`:

1. **Internal Package Path vs. CLI Naming:** Keep internal Python package directory `src/cloakroom/` during Core MVP to preserve Git blame/history and avoid rename churn, while registering `cloak` and `cloakd` CLI entry points (plus backward-compatible `cloakroom`) in `pyproject.toml`. *(If the team elects a one-time atomic rename to `src/cloakkernel/`, Dev C completes it in `C-00` before Stage 1 and every `src/cloakroom/` path below maps 1:1.)*
2. **Python Version Specifier:** Confirm locking `requires-python = ">=3.12"` (matching v2.1) vs. retaining `>=3.11` (current `pyproject.toml`).
3. **Provisional Handle Format:** Isolate handle formatting behind a single helper in `ports/handles.py` defaulting to session-issued `[TYPE_N]` (matching current `vault/engine.py`) until Task `C-03` executes Verification Task #4 (`[ACCT_1#k3f]` vs. `[ACCT_1]`).
4. **Initial Approval Wait Profile:** Default `config/` timeout settings to `host_wait_seconds = 30`, `approval_ttl_seconds = 300`, and `downstream_timeout_seconds = 60`, subject to empirical host profiling in Task `C-03` (Verification Task #3).

---

## 3. Expected Directory Structure & Exclusive File Ownership Matrix

### 3.1 Expected Repository Layout

```text
src/cloakroom/
├── __init__.py, __main__.py, cli.py          # [Dev C] Thin entry points & CLI router
├── ports/                                    # [Dev C] Frozen hexagonal Protocols & DTOs
│   ├── __init__.py, types.py, handles.py
│   ├── registry.py, vault.py, policy.py
│   ├── ledger.py, snapshots.py, dispatcher.py
├── pipeline/                                 # [Dev C] Thin 9-stage composition root
│   ├── __init__.py, orchestrator.py
├── configuration/, errors/, observability/   # [Dev C] Shared foundation
├── canonical.py, serialization.py, contracts.py # [Dev C] Shared foundation
├── vault/                                    # [Dev A] Envelope crypto, session handles, Hydrator
├── cloak/                                    # [Dev A] Frozen privacy pipeline, escaping, filter
├── registry/                                 # [Dev A] tool_bindings.yaml + mcp.lock.json DriftWatch
├── policy/                                   # [Dev A] Pure PolicyPort, TaintTracker, egress extractor
├── discovery/                                # [Dev A] Zero-torch rank-bm25 Facade + schema rewriter
├── ledger/                                   # [Dev B] ledger.db WAL, triggers, signing, crash recovery, anchoring
├── snapshots/                                # [Dev B] 0700 reflink/AES-GCM, SQLite backup, LIFO undo
├── gateway/                                  # [Dev B] cloakd flock/UDS, stdio shim, client pool, MCP adapter, confinement
├── controlroom/                              # [Dev B] FastAPI + SSE + escaped 4-view UI
├── onboarding/                               # [Dev B] cloak init config wrapper & binding wizard
└── replay/                                   # [Dev B] Strict & Diff cassette replay server
packs/paperwork/                              # [Dev B] documents/, finance/, inbox/, mail_sender/, bindings.yaml
data/synthetic/                               # [Dev B] Synthetic Medical Bill dataset & injection fixtures
tests/
├── unit/                                     # Partitioned strictly by test filename prefix
├── security/                                 # Partitioned strictly by test filename prefix
├── harness/                                  # [Dev B] scripted_host.py
├── fixtures/                                 # [Dev C] Shared integration fixtures
└── integration/                              # [Dev C] Compounding Gate 1-4 E2E tests
benchmarks/
├── eval_security_privacy.py                  # [Dev A] Experiments 1, 2 & 4
├── eval_transactions_latency.py              # [Dev B] Experiments 3 & 5
└── results/                                  # [Dev C] Committed benchmark artifacts
docs/
├── LIMITS.md                                 # [Dev A] Honest data-minimization limits
├── status/dev-a.md                           # [Dev A] Dev A task status file (initialized in C-00)
├── status/dev-b.md                           # [Dev B] Dev B task status file (initialized in C-00)
└── verification_log.md                       # [Dev C] Section 11.3 empirical verification log
```

### 3.2 Comprehensive File Ownership Matrix

| File / Directory | Dev A | Dev B | Dev C |
| :--- | :--- | :--- | :--- |
| `pyproject.toml`, `uv.lock`, `.importlinter`, `.pre-commit-config.yaml`, `.github/workflows/**` | No modification | No modification | **Exclusive owner** |
| `src/cloakroom/ports/**` | Read-only (request changes via Dev C) | Read-only (request changes via Dev C) | **Exclusive owner** |
| `src/cloakroom/pipeline/**` | No modification | No modification | **Exclusive owner** |
| `src/cloakroom/cli.py`, `__main__.py`, `__init__.py` | No modification | No modification | **Exclusive owner** |
| `src/cloakroom/contracts.py`, `canonical.py`, `serialization.py`, `errors/**`, `observability/**`, `configuration/**` | Read-only | Read-only | **Exclusive owner** |
| `config/**` | Read-only | Read-only | **Exclusive owner** |
| `src/cloakroom/vault/**` | **Exclusive owner** | No modification | Review & merge only |
| `src/cloakroom/cloak/**` | **Exclusive owner** | No modification | Review & merge only |
| `src/cloakroom/registry/**` | **Exclusive owner** | No modification | Review & merge only |
| `src/cloakroom/policy/**` | **Exclusive owner** | No modification | Review & merge only |
| `src/cloakroom/discovery/**` | **Exclusive owner** | No modification | Review & merge only |
| `src/cloakroom/ledger/**` | No modification | **Exclusive owner** | Review & merge only |
| `src/cloakroom/snapshots/**` | No modification | **Exclusive owner** | Review & merge only |
| `src/cloakroom/gateway/**` | No modification | **Exclusive owner** | Review & merge only |
| `src/cloakroom/controlroom/**` | No modification | **Exclusive owner** | Review & merge only |
| `src/cloakroom/onboarding/**` | No modification | **Exclusive owner** | Review & merge only |
| `src/cloakroom/replay/**` | No modification | **Exclusive owner** | Review & merge only |
| `packs/paperwork/**`, `data/synthetic/**`, `tests/harness/**` | No modification | **Exclusive owner** | Review & merge only |
| `tests/unit/test_{cloak,detectors,gazetteer,vault,registry,policy,discovery}*.py` | **Exclusive owner** | No modification | Review & merge only |
| `tests/security/test_{cloak,privacy,vault,policy,redteam}*.py` | **Exclusive owner** | No modification | Review & merge only |
| `tests/unit/test_{ledger,snapshots,gateway,controlroom,onboarding,replay,paperwork}*.py` | No modification | **Exclusive owner** | Review & merge only |
| `tests/unit/test_{errors,observability,configuration}.py`, `tests/security/test_{boundaries,serialization}.py`, `tests/integration/**`, `tests/fixtures/**` | No modification | No modification | **Exclusive owner** |
| `benchmarks/eval_security_privacy.py` | **Exclusive owner** | No modification | Review & merge only |
| `benchmarks/eval_transactions_latency.py` | No modification | **Exclusive owner** | Review & merge only |
| `benchmarks/results/**` | No modification | No modification | **Exclusive owner** |
| `docs/LIMITS.md`, `docs/status/dev-a.md` *(after `C-00` init)* | **Exclusive owner** | No modification | Review & merge only |
| `docs/status/dev-b.md` *(after `C-00` init)* | No modification | **Exclusive owner** | Review & merge only |
| `progress.md`, `roadmap.md`, `implementation.md`, `docs/verification_log.md`, `README.md` | Read-only | Read-only | **Exclusive owner** |

### 3.3 Remaining Exceptional Conflict Risks & Mitigations

Strict directory ownership eliminates expected file-level merge conflicts between Dev A and Dev B, though three operational risks can still occur if discipline slips:

1. **Unplanned Dependency Changes (`pyproject.toml` / `uv.lock`):** Neither Dev A nor Dev B may add packages themselves. Dev C pre-locks all Core MVP dependencies (`import-linter`, `rank-bm25`, `fastapi`, `uvicorn`, `hypothesis`, `httpx`) in `C-00`. Any later dependency request is merged by Dev C directly into `integration` before the requesting feature branch rebases.
2. **Mid-Stage Port Contract Amendments (`ports/`):** If a developer discovers a missing field or method on a `ports/` protocol during implementation, they raise a brief contract-change request with Dev C instead of editing `ports/` on a feature branch. Dev C lands the backward-compatible contract update on `integration` first, and both developers rebase.
3. **Accidental Formatter or IDE Auto-Imports Touching Unowned Files:** Developers run `ruff` strictly against their owned paths and run `git diff --name-only origin/integration` prior to every push and PR; Dev C rejects any PR that modifies an unowned file.

---

## 4. Locked Interface Contracts (Established in Stage 0 Before Parallel Development)

### 4.1 Hexagonal Import Boundaries (`.importlinter`)

CI executes `uv run lint-imports` on every PR and integration merge to mechanically enforce:
* **Ports Purity:** `cloakroom.ports` may import only Python stdlib, `pydantic`, and `cloakroom.errors`.
* **Feature Independence:** Sibling feature packages (`vault`, `cloak`, `registry`, `policy`, `discovery`, `ledger`, `snapshots`, `gateway`, `controlroom`, `onboarding`, `replay`) may import `cloakroom.ports`, `cloakroom.errors`, `cloakroom.canonical`, `cloakroom.observability`, and `cloakroom.configuration`, and must **never** import one another directly.
* **Sole-Decrypt `Hydrator` Invariant:** Calling `VaultStorage` decryption primitives or internal decrypt methods is forbidden everywhere outside `cloakroom.vault.hydrator`.
* **Composition Root Only:** Only `cloakroom.pipeline` and `cloakroom.cli` may import and wire concrete feature implementations together.

### 4.2 Shared Data Structures (`src/cloakroom/ports/types.py`)

```python
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, IntEnum
from typing import Any, Literal


class ReversibilityClass(str, Enum):
    R0 = "R0"  # Pure read (never cached)
    R1 = "R1"  # Ephemeral / idempotent scratch
    R2 = "R2"  # Local mutable (pre-state snapshot + checksum LIFO undo)
    R3 = "R3"  # Compensable via declared inverse_tool
    R4 = "R4"  # Irreversible external effect (mandatory approval)


class SinkClass(str, Enum):
    LOCAL_CLOSED = "LOCAL_CLOSED"
    LOCAL_DEVICE = "LOCAL_DEVICE"
    OPEN_WORLD = "OPEN_WORLD"
    EXTERNAL_RECIPIENT = "EXTERNAL_RECIPIENT"


class Confidentiality(IntEnum):
    PUBLIC = 0
    INTERNAL = 1
    CONFIDENTIAL = 2


class Integrity(IntEnum):
    UNTRUSTED = 0
    LOCAL_VERIFIED = 1
    TRUSTED_USER = 2


class PolicyAction(str, Enum):
    ALLOW = "ALLOW"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    HARD_DENY = "HARD_DENY"


class WalStatus(str, Enum):
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    DISPATCHED = "DISPATCHED"
    COMMITTED = "COMMITTED"
    UNCERTAIN = "UNCERTAIN"
    FAILED = "FAILED"
    COMPENSATED = "COMPENSATED"
    COMPENSATION_CONFLICT = "COMPENSATION_CONFLICT"
    COMPENSATION_FAILED = "COMPENSATION_FAILED"
    DENIED = "DENIED"


class PinStatus(str, Enum):
    OK = "OK"
    LOW_SEVERITY_DRIFT = "LOW_SEVERITY_DRIFT"
    QUARANTINED_SCHEMA_DRIFT = "QUARANTINED_SCHEMA_DRIFT"


@dataclass(frozen=True)
class ToolBinding:
    server_id: str
    tool_name: str
    r_class: ReversibilityClass = ReversibilityClass.R4
    sink_class: SinkClass = SinkClass.OPEN_WORLD
    egress_fields: tuple[str, ...] = ()
    snapshot_kind: Literal["none", "fs", "sqlite"] = "none"
    snapshot_target: str | None = None
    quiescence_model: Literal["coordinated", "between_calls", "unsafe"] = "unsafe"
    sandboxed_scratch: bool = False
    inverse_tool: str | None = None
    inverse_arg_map: dict[str, str] = field(default_factory=dict)
    reconcile_probe: str | None = None
    content_policy: Literal["withhold_non_text", "allow_media"] = "withhold_non_text"
    dynamic_description_patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class HandleMetadata:
    handle_token: str
    session_id: str
    entity_type: str
    confidentiality: Confidentiality
    integrity: Integrity
    origin_entry_id: str
    allowed_sinks: frozenset[SinkClass]


@dataclass(frozen=True)
class HydratedPreview:
    hydrated_payload_hash: str  # SHA-256(canonical_json(hydrated_args))
    escaped_plain_text: str  # Strictly plain-text preview for Control Room


@dataclass(frozen=True)
class TaintSource:
    source_id: str
    tool_id: str
    integrity: Integrity
    introduced_at: datetime
    dismissed_by_user: bool = False


@dataclass(frozen=True)
class DeclassificationGrant:
    grant_id: str
    scope: Literal["single_action", "destination", "source"]
    target_value: str
    expires_at: datetime
    approved_by: str


@dataclass(frozen=True)
class PolicyDecision:
    action: PolicyAction
    reason_code: str
    taint_lineage: tuple[str, ...]
    destination_flags: tuple[str, ...] = ()  # e.g., "UNKNOWN_DOMAIN", "HOMOGLYPH_WARNING"


@dataclass(frozen=True)
class PinVerificationResult:
    status: PinStatus
    structural_schema_hash: str
    binding_hash: str
    description_diff: str | None = None
    severity_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class SnapshotReceipt:
    pre_snapshot_ref: str
    pre_checksum: str
    snapshot_kind: Literal["fs", "sqlite"]


@dataclass(frozen=True)
class RollbackReport:
    status: Literal["COMPENSATED", "CONFLICT_STALE_STATE", "COMPENSATION_FAILED"]
    restored_entry_ids: tuple[str, ...]
    conflict_diff: str | None = None
    synthetic_notice: str | None = None


@dataclass(frozen=True)
class WalEntry:
    seq_no: int
    entry_id: str
    session_id: str
    tx_id: str
    jsonrpc_req_id: str
    traceparent: str
    semantic_dedup_key: str | None
    tool_id: str
    structural_schema_hash: str
    binding_hash: str
    reversibility_class: ReversibilityClass
    sink_class: SinkClass
    taint_sources_in: tuple[str, ...]
    taint_sources_out: tuple[str, ...]
    cloaked_args_json: str
    cloaked_result_json: str | None
    hydrated_payload_hash: str | None
    pre_snapshot_ref: str | None
    pre_checksum: str | None
    post_checksum: str | None
    status: WalStatus
    prev_hash: str
    entry_hash: str
    entry_signature: bytes
```

### 4.3 Port Protocols (`src/cloakroom/ports/*.py`)

```python
from __future__ import annotations

from typing import Any, Protocol


class RegistryPort(Protocol):
    def get_binding(self, server_id: str, tool_name: str) -> ToolBinding: ...
    def verify_pin(
        self, server_id: str, tool_name: str, input_schema: dict[str, Any], description: str
    ) -> PinVerificationResult: ...
    def accept_pin(self, server_id: str, tool_name: str, approver: str) -> str: ...


class VaultPort(Protocol):
    def validate_session_handles(
        self, session_id: str, tokens: list[str]
    ) -> list[HandleMetadata]: ...
    def register_issued_handle(self, session_id: str, meta: HandleMetadata) -> None: ...
    def compute_hydrated_hash_and_preview(
        self, session_id: str, cloaked_args: dict[str, Any]
    ) -> HydratedPreview: ...

    # decrypt() is intentionally omitted from public ports; HydratorPort is the sole caller.


class HydratorPort(Protocol):
    def hydrate_verified(
        self, session_id: str, cloaked_args: dict[str, Any], expected_hydrated_hash: str
    ) -> dict[str, Any]: ...


class PolicyPort(Protocol):
    def decide(
        self,
        handles: tuple[HandleMetadata, ...],
        taint_sources: tuple[TaintSource, ...],
        grants: tuple[DeclassificationGrant, ...],
        binding: ToolBinding,
        egress_destinations: tuple[str, ...],
        trusted_contacts: frozenset[str],
        server_hints: dict[str, bool] | None = None,
    ) -> PolicyDecision: ...


class LedgerPort(Protocol):
    def check_inflight_retry(self, session_id: str, jsonrpc_req_id: str) -> WalEntry | None: ...
    def check_post_commit_duplicate(self, semantic_dedup_key: str) -> WalEntry | None: ...
    def append_transition(self, draft: dict[str, Any]) -> WalEntry: ...
    def transition_status(
        self, entry_id: str, new_status: WalStatus, **fields: Any
    ) -> WalEntry: ...
    def recover_on_startup(self) -> list[WalEntry]: ...
    def verify_chain(self) -> tuple[bool, str | None]: ...
    def get_trusted_contacts(self) -> frozenset[str]: ...
    def promote_trusted_contact(self, address: str, approver: str) -> None: ...


class SnapshotPort(Protocol):
    def capture_pre_state(
        self, binding: ToolBinding, hydrated_args: dict[str, Any], entry_id: str
    ) -> SnapshotReceipt: ...
    def compute_post_checksum(self, binding: ToolBinding, hydrated_args: dict[str, Any]) -> str: ...
    def verify_and_restore_lifo(self, entries: list[WalEntry]) -> RollbackReport: ...
    def expire_snapshots(self) -> int: ...


class DispatcherPort(Protocol):
    async def list_tools(self, server_id: str) -> list[dict[str, Any]]: ...
    async def call_tool(
        self, server_id: str, tool_name: str, hydrated_args: dict[str, Any], timeout_s: float
    ) -> dict[str, Any]: ...
    async def read_resource(self, server_id: str, uri: str, timeout_s: float) -> dict[str, Any]: ...
    async def shutdown(self) -> None: ...
```

### 4.4 Standardized Error-Handling Conventions

All host-facing structured errors return static, secret-free codes and never leak raw OS paths, argument values, or existence oracles:

| Error Code | Trigger Condition |
| :--- | :--- |
| `QUARANTINED_SCHEMA_DRIFT` | Tier-1 structural schema/binding hash mismatch or unapproved Tier-2 high-severity description mutation. |
| `DUPLICATE_OF_RECEIPT` | Post-commit identical `R2`–`R4` call within the same `tx_id` without confirmation or `idempotency_nonce`. |
| `UNKNOWN_HANDLE` | Uniform error for any handle-shaped token not issued in the current `session_id` (zero existence oracle). |
| `POLICY_BLOCKED` | `HARD_DENY` returned by `PolicyPort.decide(...)`. |
| `ACTION_DENIED_BY_USER` | Operator denied approval in Control Room or approval TTL expired. |
| `PENDING_APPROVAL` | Approval wait exceeded host wait profile; returns `approval_id` for `inspect_status` polling. |
| `UNCERTAIN_OUTCOME` | Transport timeout or downstream crash after durable `DISPATCHED` flush (never auto-retried for `R2`–`R4`). |
| `CONFLICT_STALE_STATE` | Undo pre-check detected `current_checksum != post_checksum`; returns three-way diff reference without modifying disk. |
| `PROTOCOL_CAPABILITY_BLOCKED` | Downstream server attempted `sampling/createMessage` or `elicitation/create` while blocked by default. |
| `CLOAKED_ERROR` | Downstream explicit error after secret/path scrubbing through the cloak pipeline. |
| `NO_RECORDED_RESPONSE` | Cloaked Cassette Replay Diff Mode encountered a tool call absent from the recorded cassette. |

---

## 5. Parallel Development & Sequential Integration Workflow

```mermaid
flowchart LR
    subgraph S0["Stage 0: Contract Lock"]
        C00["C-00 (Dev C)\nports/ + .importlinter + deps"]
    end

    subgraph S1["Stage 1: Core Foundations (Parallel)"]
        A01["A-01 (Dev A)\nPhase 6 Cloak Freeze"]
        A02["A-02 (Dev A)\nPhase 5 Vault v2.1 + Hydrator"]
        B01["B-01 (Dev B)\nPhase 7 WAL Ledger + Signing"]
        B02["B-02 (Dev B)\nDocuments Server + Scripted Host"]
    end

    C01{{"C-01 (Dev C)\nGate 1 Integration"}}

    subgraph S2["Stage 2: Policy, Snapshots & Daemon (Parallel)"]
        A03["A-03 (Dev A)\nRegistry + DriftWatch Pinning"]
        A04["A-04 (Dev A)\nPure PolicyPort + Taint + Egress"]
        B03["B-03 (Dev B)\nSnapshots + Verified LIFO Undo"]
        B04["B-04 (Dev B)\ncloakd + Stdio Shim + Protocol"]
    end

    C02{{"C-02 (Dev C)\nGate 2: 9-Stage Pipeline Wiring"}}

    subgraph S3["Stage 3: Discovery, Control Room & Pack (Parallel)"]
        A05["A-05 (Dev A)\nPhase 9 Zero-Torch BM25 Facade"]
        B05["B-05 (Dev B)\nPhase 10 Hardened Control Room"]
        B06["B-06 (Dev B)\nPhase 11 Pack Servers + Init Wizard"]
    end

    C03{{"C-03 (Dev C)\nGate 3: Full CLI + Host Verification"}}

    subgraph S4["Stage 4: Replay, Red-Team & MVP Release (Parallel)"]
        A06["A-06 (Dev A)\nAdaptive Red-Team & Privacy Eval"]
        B07["B-07 (Dev B)\nCassette Replay & Latency Eval"]
    end

    C04{{"C-04 (Dev C)\nMVP Release Gate -> main (v0.2.0-mvp)"}}

    subgraph S5["Stage 5: Post-MVP & Production Baseline (Parallel)"]
        A07["A-07 (Dev A)\nFull AgentDojo & Pinning Eval"]
        B08["B-08 (Dev B)\nPhase 12 Write-Path Optimization"]
        B09["B-09 (Dev B)\nPhase 15 OS Confinement & Anchoring"]
        B10["B-10 (Dev B)\nPhase 16 Control Room UI Polish"]
    end

    C05{{"C-05 (Dev C)\nProduction Release -> main (v1.0.0)"}}

    C00 --> A01 & A02 & B01 & B02
    A01 & A02 & B01 & B02 --> C01
    C01 --> A03 & A04 & B03 & B04
    A03 & A04 & B03 & B04 --> C02
    C02 --> A05 & B05 & B06
    A05 & B05 & B06 --> C03
    C03 --> A06 & B07
    A06 & B07 --> C04
    C04 --> A07 & B08 & B10
    B08 --> B09
    A07 & B09 & B10 --> C05
```

### 5.1 Controlled Sequential Integration Cycle (Every Feature PR)

1. Dev A or Dev B completes assigned task strictly within owned files.
2. Developer runs local unit/security tests, `ruff`, `mypy`, and `lint-imports` until 100% green.
3. Developer updates their owned status file (`docs/status/dev-a.md` or `docs/status/dev-b.md`) to `UNIT TESTED` / `PR READY`, commits, and pushes their feature branch.
4. Developer opens a Pull Request targeting **`integration`** (never `main`).
5. Dev C reviews file-ownership boundaries (`git diff --name-only`), port compliance, security invariants, and test thoroughness.
6. Dev C merges **one PR at a time** into `integration` using `git merge --no-ff`.
7. Dev C executes compounding integration tests and the full test suite (`ruff`, `mypy`, `lint-imports`, `pytest --cov-branch`).
8. Dev C confirms zero regressions and updates `progress.md` to `INTEGRATED` / `VERIFIED`.
9. Only after Dev C pushes the verified `integration` branch may dependent downstream milestones proceed.

### 5.2 Explicit Waiting Rules

| Condition | Explicit Rule |
| :--- | :--- |
| **Both Dev A & Dev B wait for Dev C** | Before Stage 1 (`C-00` port lock) and at every Integration Gate (`C-01`, `C-02`, `C-03`, `C-04`) before starting tasks that depend on newly integrated components. |
| **Dev A waits for Dev B (strictly via Dev C's `integration`)** | Never base work on an unmerged Dev B branch. `A-06` (end-to-end red-team suite) waits until `C-03` merges `B-05` and `B-06` into `integration`. `A-07` waits until `C-04` completes. |
| **Dev B waits for Dev A (strictly via Dev C's `integration`)** | Never base work on an unmerged Dev A branch. `B-05` (Control Room de-cloaked view & pin diff) and `B-06` (`cloak init` first-pin review) depend on `A-03`/`A-04` contracts merged at `C-02`. |
| **Dev C waits for Dev A & Dev B** | Dev C merges individual PRs sequentially as soon as each arrives (e.g., merging `A-01` immediately while `B-02` is still running), and closes a Gate (`C-01`..`C-05`) only after all prerequisite PRs for that stage are merged and green. |
| **Tasks safe to execute in parallel** | Stage 1: (`A-01`, `A-02`) $\parallel$ (`B-01`, `B-02`). Stage 2: (`A-03`, `A-04`) $\parallel$ (`B-03`, `B-04`). Stage 3: (`A-05`) $\parallel$ (`B-05`, `B-06`). Stage 4: (`A-06`) $\parallel$ (`B-07`). Stage 5: (`A-07`) $\parallel$ (`B-08` $\rightarrow$ `B-09`, `B-10`). |
| **When integration fails** | Dev C immediately reverts the offending merge commit on `integration` (`git revert -m 1 HEAD --no-edit`), pushes the clean revert, marks the task `BLOCKED` in `progress.md` with the exact failure log, and returns it to the owning developer to fix on their feature branch. **Never** debug directly on `integration` or force-push `integration`. |

---

## 6. Git Branching Model & Exact Commands

### 6.1 Branching Convention
* `main` — Stable, validated releases only (`v0.1.0` $\rightarrow$ `v0.2.0-mvp` $\rightarrow$ `v1.0.0`). Updated only by Dev C from verified `integration`.
* `integration` — Dev C's continuously verified integration branch, created from `main` (`415e167`) in `C-00`.
* `feature/dev-a/<task-id>-<short-name>` — Dev A's feature branches (e.g., `feature/dev-a/a01-cloak-freeze`).
* `feature/dev-b/<task-id>-<short-name>` — Dev B's feature branches (e.g., `feature/dev-b/b01-wal-ledger`).
* `chore/dev-c/<task-id>-<short-name>` — Dev C's contract/wiring branches targeting `integration`.

> **Non-Negotiable Git Rule:** Never execute `git push --force` on `main` or `integration`. Rebasing and `--force-with-lease` are permitted **only** on private, unmerged `feature/*` branches.

### 6.2 Initial Repository Setup (All Developers)
```bash
git clone <REPO_URL> cloakkernel
cd cloakkernel
git fetch --all --prune
uv sync --all-extras --dev

# Dev C ONLY (one-time bootstrap of integration branch from main):
git checkout main
git pull --ff-only origin main
git checkout -b integration
git push -u origin integration
```

### 6.3 Before Starting Any New Task (Dev A & Dev B)
```bash
# 1. Confirm prerequisite gate is merged on origin/integration first!
git fetch origin --prune
git checkout integration
git pull --ff-only origin integration

# 2. Branch cleanly from the latest verified integration head
git checkout -b feature/dev-a/a01-cloak-freeze   # or feature/dev-b/<task-id>-<short-name>
```

### 6.4 During Development (Dev A & Dev B)
```bash
# Confirm ONLY exclusively owned files are modified
git status --short

# Run quality & boundary checks locally
uv run ruff check src/cloakroom/<owned_dir> tests/
uv run ruff format --check src/cloakroom/<owned_dir> tests/
uv run mypy src tests
uv run lint-imports
uv run pytest tests/unit/test_<owned_module>.py -W error -v

# Stage ONLY owned files explicitly (never blind `git add -A`)
git add src/cloakroom/<owned_dir> tests/unit/test_<owned_module>.py docs/status/dev-a.md
git commit -m "feat(cloak): A-01 implement literal-token escaping and atomic plan/commit"
git push -u origin feature/dev-a/a01-cloak-freeze
```

### 6.5 Opening a Pull Request (Dev A & Dev B)
* Target branch: **`integration`** (never `main`).
* Title format: `[<TASK-ID>] <Concise summary>`.
* Pre-PR self-check:
  ```bash
  # Must list ONLY files owned by you in Section 3.2:
  git diff --name-only origin/integration..HEAD
  ```
* Update `docs/status/dev-a.md` (or `docs/status/dev-b.md`) to `PR READY` before requesting Dev C review.

### 6.6 Sequential Integration & Failure Recovery (Dev C)
```bash
# 1. Refresh local integration
git fetch origin --prune
git checkout integration
git pull --ff-only origin integration

# 2. Audit file ownership strictly before merging
git diff --name-only integration..origin/feature/dev-a/a01-cloak-freeze

# 3. Merge with --no-ff to maintain an atomic revert boundary
git merge --no-ff origin/feature/dev-a/a01-cloak-freeze -m "merge: integrate A-01 privacy pipeline freeze"

# 4. Run full compounding verification suite
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src tests
uv run lint-imports
uv run pytest tests/unit tests/security tests/integration -W error --cov=cloakroom --cov-branch

# 5a. If ALL checks pass: update progress.md to INTEGRATED / VERIFIED and push
git add progress.md
git commit -m "docs(progress): mark A-01 integrated and verified"
git push origin integration

# 5b. If ANY check fails: cleanly revert the merge commit without rewriting shared history
git revert -m 1 HEAD --no-edit
git push origin integration
```

### 6.7 Synchronizing Local Branches After Dev C Merges (Dev A & Dev B)
* **When to rebase vs. merge:**
  * Use **`git rebase origin/integration`** on your personal, unmerged `feature/*` branch to stay cleanly up to date with newly merged ports or sibling components.
  * Never rebase `integration` or `main`; Dev C always uses `git merge --no-ff` on shared branches.
```bash
# Refresh local integration first
git fetch origin --prune
git checkout integration
git pull --ff-only origin integration

# Rebase an active personal feature branch onto updated integration
git checkout feature/dev-b/b03-snapshots-undo
git rebase origin/integration

# Re-run tests after rebase, then update remote personal branch safely
uv run lint-imports && uv run pytest tests/unit/test_snapshots.py -W error -v
git push --force-with-lease origin feature/dev-b/b03-snapshots-undo
```
* **Recovering from an unexpected rebase conflict:**
  ```bash
  git rebase --abort
  # Inspect which file conflicted; if an unowned file was edited accidentally, remove changes to it:
  git checkout origin/integration -- <unowned_file_path>
  ```

### 6.8 Release to `main` (Dev C Only — Gate 3 `v0.2.0-mvp` & Gate 4 `v1.0.0`)
```bash
git fetch origin --prune
git checkout main
git pull --ff-only origin main
git merge --no-ff origin/integration -m "release: CloakKernel Core MVP v0.2.0-mvp"

# Release Validation Checklist Commands
uv run ruff check src tests
uv run ruff format --check src tests
uv run mypy src tests
uv run lint-imports
uv run pytest tests/unit tests/security tests/integration -W error --cov=cloakroom --cov-branch
uv build

git tag -a v0.2.0-mvp -m "CloakKernel Core MVP release"
git push origin main --tags
```

---

## 7. Testing Strategy & Verification Commands

Commands derive directly from the active `pyproject.toml` CI setup (`uv`, `ruff`, strict `mypy`, `pytest` with branch coverage and warnings-as-errors). Commands for newly introduced Stage 0 tools (`lint-imports` via `import-linter`, `hypothesis`) are explicitly marked *(added in `C-00`)*.

### 7.1 Dev A & Dev B — Isolated Unit & Security Testing
* Test each module strictly against in-memory `ports/` fakes without importing sibling concrete packages.
* Cover normal execution, boundary/edge cases, invalid/malformed inputs, error-handling paths, and module security invariants (e.g., zero existence oracle, zero vault mutation on withhold, 100% branch coverage on `PolicyPort`).
* **Execution commands:**
  ```bash
  uv run ruff check src tests
  uv run ruff format --check src tests
  uv run mypy src tests
  uv run lint-imports                                  # (added in C-00)
  uv run pytest tests/unit/test_<module>.py -W error -v
  ```

### 7.2 Dev C — Compounding Integration Testing
* Executed after **every** merge into `integration`:
  * Verifies real component interactions across `ports/` boundaries.
  * Verifies contract compliance, error propagation, and secret/path scrubbing.
  * Runs the full regression suite and updates `progress.md`.
* **Execution commands:**
  ```bash
  uv run lint-imports                                  # (added in C-00)
  uv run pytest tests/unit tests/security tests/integration -W error --cov=cloakroom --cov-branch
  ```

### 7.3 Final System Validation (Before Merging `integration` $\rightarrow$ `main`)
* **End-to-End Functionality:** 4-minute "Medical Bill Reconciliation" workflow passes 3 consecutive runs on both `tests/harness/scripted_host.py` and a live MCP host.
* **Architectural Compliance:** `uv run lint-imports` green; `torch` and `sentence-transformers` verified absent from `uv.lock`.
* **Security & Reliability:** Zero seeded PII leaks; zero unapproved `R4`/tainted `R2` writes; 0% adaptive bypass success on `test_redteam_suite.py`; `kill -9` at every WAL state lands safely in `UNCERTAIN`; concurrent external file edit returns `CONFLICT_STALE_STATE` with 0% clobbering; headless XSS/CSRF check passes on Control Room. *(For `v1.0.0`: OS confinement blocks `~/.cloak/`, `cloakd.sock`, and keychain access; external checkpoint anchor catches local ledger swap.)*
* **Performance & Durability:** Reproducible `R0`/`R2`/`R4` latency benchmarks (`fullfsync` ON/OFF) committed to `benchmarks/results/`.
* **Packaging & Documentation:** `uv build` wheel installs and passes smoke tests in a clean virtual environment; `README.md`, `docs/LIMITS.md`, `docs/verification_log.md`, and `progress.md` match shipped behavior.

---

## 8. Task-Level Implementation Instructions

Every task below maps to a phase in `roadmap.md`, has exactly one primary owner, and lists all 15 operational fields.

---

### Stage 0: Team Alignment & Hexagonal Contract Lock

#### Task `C-00`: Hexagonal Ports, Shared DTOs, `import-linter` & Zero-Torch Dependency Lock
1. **Task ID:** `C-00`
2. **Development Phase:** Phase 4 (M4.2 — Foundation Alignment)
3. **Task Description:** Bootstrap `integration` from `main` (`415e167`), define the frozen `src/cloakroom/ports/` protocols and v2.1 DTOs, add v2.1 static error codes and `~/.cloak/` config schemas, configure `.importlinter` in CI, lock zero-torch MVP dependencies, register `cloak`/`cloakd` CLI scripts, and initialize developer status files and `docs/verification_log.md`.
4. **Responsible Developer:** Dev C
5. **Exact Files Owned:** `pyproject.toml`, `uv.lock`, `.importlinter`, `.github/workflows/ci.yml`, `src/cloakroom/ports/**`, `src/cloakroom/errors/__init__.py`, `src/cloakroom/configuration/models.py`, `src/cloakroom/configuration/loader.py`, `docs/status/dev-a.md` (initial stub), `docs/status/dev-b.md` (initial stub), `docs/verification_log.md`, `progress.md`.
6. **Files Must Not Modify:** `src/cloakroom/vault/**`, `src/cloakroom/cloak/**`.
7. **Prerequisites:** Team sign-off on Section 2 Stage 0 conventions.
8. **Implementation Steps:**
   1. Create `integration` branch from `main` (`415e167`) and branch `chore/dev-c/c00-hexagonal-ports`.
   2. Update `pyproject.toml` with zero-torch Core MVP dependencies (`import-linter`, `rank-bm25`, `fastapi`, `uvicorn`, `hypothesis`, `httpx`), register `cloak` and `cloakd` scripts, and run `uv lock`.
   3. Create `src/cloakroom/ports/` (`__init__.py`, `types.py`, `handles.py`, `registry.py`, `vault.py`, `policy.py`, `ledger.py`, `snapshots.py`, `dispatcher.py`) matching Section 4.2–4.3.
   4. Add Section 4.4 static error codes to `src/cloakroom/errors/__init__.py` and add `~/.cloak/` paths + host timeout profile models to `src/cloakroom/configuration/`.
   5. Create `.importlinter` enforcing Section 4.1 rules and add `uv run lint-imports` to `.github/workflows/ci.yml`.
   6. Initialize `docs/status/dev-a.md`, `docs/status/dev-b.md`, and `docs/verification_log.md`.
9. **Expected Inputs & Outputs:** Input: `main` (`415e167`) + v2.1 blueprint. Output: Green `integration` branch with importable `ports` and CI-enforced `.importlinter`.
10. **Unit/Integration Tests:** `uv run ruff check src tests`, `uv run mypy src tests`, `uv run lint-imports`, `uv run pytest tests/unit/test_errors.py tests/unit/test_configuration.py tests/security/test_boundaries.py -W error`.
11. **Git Commands:**
    ```bash
    git checkout main && git pull --ff-only origin main
    git checkout -b integration
    git checkout -b chore/dev-c/c00-hexagonal-ports
    # implement and test, then:
    git add pyproject.toml uv.lock .importlinter .github/workflows/ci.yml src/cloakroom/ports src/cloakroom/errors src/cloakroom/configuration docs/ progress.md
    git commit -m "chore(arch): C-00 lock v2.1 hexagonal ports, DTOs, zero-torch deps, and import-linter"
    git checkout integration && git merge --no-ff chore/dev-c/c00-hexagonal-ports
    git push -u origin integration
    ```
12. **Pull Request Requirements:** Contract review sign-off from Dev A and Dev B before merging into `integration`.
13. **Integration Owner Actions:** Push `integration`, update `progress.md`, and announce Gate 0 open.
14. **Waiting Conditions:** Dev A (`A-01`, `A-02`) and Dev B (`B-01`, `B-02`) **must wait** until `C-00` is pushed to `origin/integration`.
15. **Definition of Done:** CI and `lint-imports` pass on `integration`; `torch` is absent from `uv.lock`; Dev A and Dev B confirm clean `uv sync`.

---

### Stage 1: Core Foundations (Dev A & Dev B in Parallel)

#### Task `A-01`: Privacy Pipeline Freeze, Literal-Token Escaping & Multimodal Fail-Closed Filter
1. **Task ID:** `A-01`
2. **Development Phase:** Phase 6 (M6.2 — Privacy Pipeline Freeze)
3. **Task Description:** Harden `src/cloakroom/cloak/` to v2.1 guarantees: refactor into pure plan + single atomic commit (zero vault mutation on withhold), normalize and withhold split `data:` URIs, escape attacker-planted literal handle tokens, neutralize untrusted markdown images and external URLs, enforce `ToolBinding.content_policy` multimodal withholding, and author `docs/LIMITS.md`.
4. **Responsible Developer:** Dev A
5. **Exact Files Owned:** `src/cloakroom/cloak/**`, `docs/LIMITS.md`, `docs/status/dev-a.md`, `tests/unit/test_cloak_pipeline.py`, `tests/unit/test_cloak_v2.py`, `tests/security/test_cloak_security.py`, `tests/security/test_privacy_audit.py`.
6. **Files Must Not Modify:** `src/cloakroom/ports/**`, `src/cloakroom/vault/**`, `pyproject.toml`, any Dev B or Dev C files.
7. **Prerequisites:** `C-00` merged on `integration`.
8. **Implementation Steps:**
   1. Author Hypothesis property tests first in `tests/unit/test_cloak_v2.py` covering split `data:` URIs, literal `[ACCT_1]` escaping, untrusted markdown image neutralization, and zero vault mutation on withhold.
   2. Update `cloak/content_filter.py` to enforce `ToolBinding.content_policy` (`withhold_non_text` default) and NFKC + ASCII whitespace/control-character normalization prior to `data:` URI withholding.
   3. Create `cloak/escaping.py` to neutralize attacker-planted handle-shaped text before real handle issuance and strip/escape markdown image syntax (`![...](...)`) and live external URLs for `Integrity.UNTRUSTED` outputs.
   4. Refactor `cloak/engine.py` into pure `plan_cloak(...)` and atomic `commit_cloak(...)` so conflicts/withholds write zero vault records.
   5. Write `docs/LIMITS.md` explicitly defining pseudonymization as local data minimization (not formal anonymization), exact-match bounds, and free-text NER limits.
9. **Expected Inputs & Outputs:** Input: Raw tool/resource payload + `ToolBinding` + source `Integrity` + `VaultPort` fake. Output: Escaped, cloaked payload or fail-closed `Withheld` result.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_cloak*.py tests/unit/test_detectors.py tests/unit/test_gazetteer.py tests/security/test_cloak_security.py tests/security/test_privacy_audit.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-a/a01-cloak-freeze
    # after local ruff, mypy, lint-imports, pytest pass:
    git add src/cloakroom/cloak docs/LIMITS.md docs/status/dev-a.md tests/unit/test_cloak*.py tests/security/test_cloak_security.py tests/security/test_privacy_audit.py
    git commit -m "feat(cloak): A-01 freeze privacy pipeline with escaping, multimodal filter, and LIMITS.md"
    git push -u origin feature/dev-a/a01-cloak-freeze
    ```
12. **Pull Request Requirements:** Target `integration`; diff strictly within owned files; Hypothesis tests + `ruff` + `mypy` + `lint-imports` pass; `docs/status/dev-a.md` set to `PR READY`.
13. **Integration Owner Actions:** Dev C reviews escaping invariants and file ownership, merges via `--no-ff`, runs full suite, and updates `progress.md`.
14. **Waiting Conditions:** Runs immediately after `C-00`, in parallel with `B-01` and `B-02`. Must merge before `C-01` closes.
15. **Definition of Done:** All property and security tests pass; zero vault state changes on withhold; `docs/LIMITS.md` verified on `integration`.

---

#### Task `A-02`: Vault v2.1 Envelope Encryption, Session-Bound Handles & Sole-Decrypt `Hydrator`
1. **Task ID:** `A-02`
2. **Development Phase:** Phase 5 (M5.2 & M5.3 — Vault v2.1 Upgrade)
3. **Task Description:** Upgrade `src/cloakroom/vault/` to v2.1 envelope encryption (OS Keychain Vault MK wrapping per-vault DEKs), implement `rotate_keys()`, Argon2id + AES-256-GCM `export_backup()`, `purge_older_than()`, fail-closed missing-key startup, per-session `issued_handles` tracking with uniform `UNKNOWN_HANDLE` rejection, and `src/cloakroom/vault/hydrator.py` as the sole caller of decryption after `hydrated_payload_hash` verification.
4. **Responsible Developer:** Dev A
5. **Exact Files Owned:** `src/cloakroom/vault/**`, `docs/status/dev-a.md`, `tests/unit/test_vault_v2.py`, `tests/security/test_vault_storage.py`.
6. **Files Must Not Modify:** `src/cloakroom/ports/**`, `src/cloakroom/cloak/**`, any Dev B or Dev C files.
7. **Prerequisites:** `C-00` merged on `integration` (branch cleanly from `integration` after `A-01` is pushed/merged to avoid self-conflict on `docs/status/dev-a.md`).
8. **Implementation Steps:**
   1. Update `vault/_owner.py` and `vault/storage.py` for `~/.cloak/vault.db` (`0600`) and wrapped DEK storage inside `vault_state`.
   2. Implement MK $\rightarrow$ DEK envelope wrapping in `vault/_keychain.py` and `vault/storage.py`; raise fail-closed `VaultError` if keychain MK is absent when `vault.db` exists (never silently generate a replacement key).
   3. Implement `rotate_keys()` (re-wrap DEK under new MK without rewriting all entity rows), `export_backup(passphrase)` (Argon2id + AES-256-GCM), and `purge_older_than(duration)` (erasure + `VACUUM`).
   4. Implement per-session `issued_handles` tracking and `validate_session_handles(session_id, tokens)` raising uniform `UNKNOWN_HANDLE` (zero existence oracle) with rate-limiting alert hooks.
   5. Implement `src/cloakroom/vault/hydrator.py` (`HydratorPort`): verify all handles are session-issued, decrypt in memory, compute `SHA-256(canonical_json(hydrated_args))`, compare constant-time against `expected_hydrated_hash`, and return hydrated args or fail closed.
9. **Expected Inputs & Outputs:** Input: Session IDs, cloaked args, `expected_hydrated_hash`, passphrases. Output: `HandleMetadata`, `HydratedPreview`, verified hydrated args dict, encrypted backup bytes.
10. **Unit/Integration Tests:** `uv run lint-imports && uv run pytest tests/unit/test_vault_v2.py tests/security/test_vault_storage.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-a/a02-vault-envelope-hydrator
    git add src/cloakroom/vault docs/status/dev-a.md tests/unit/test_vault_v2.py tests/security/test_vault_storage.py
    git commit -m "feat(vault): A-02 add envelope encryption, session handles, and Hydrator gate"
    git push -u origin feature/dev-a/a02-vault-envelope-hydrator
    ```
12. **Pull Request Requirements:** Target `integration`; `lint-imports` verifies zero decrypt calls outside `vault/hydrator.py`; tests verify missing-key fail-closed startup and zero existence oracle.
13. **Integration Owner Actions:** Dev C audits `Hydrator` constant-time digest check, merges into `integration`, runs full suite, and updates `progress.md`.
14. **Waiting Conditions:** Parallel with `B-01` and `B-02`. Required before `C-01` closes.
15. **Definition of Done:** Envelope rotation, Argon2id export, purge, session-bound validation, and sole-decrypt `Hydrator` pass all unit/security tests and are verified on `integration`.

---

#### Task `B-01`: Append-Only WAL Ledger (`ledger.db`), Signing Key, `trusted_contacts`, Dedup & Crash Recovery
1. **Task ID:** `B-01`
2. **Development Phase:** Phase 7 (M7.1 — Append-Only WAL Ledger)
3. **Task Description:** Implement `LedgerPort` backed by `~/.cloak/ledger.db` (`PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;`), SQLite append-only triggers, hash chaining + dedicated OS Keychain Ledger Signing Key (`verify_chain`), kernel-owned `trusted_contacts` table, mutating-only retry dedup + `DUPLICATE_OF_RECEIPT` check, atomic approval state transitions, and startup crash recovery (`DISPATCHED` $\rightarrow$ `UNCERTAIN`, expired approvals $\rightarrow$ `DENIED`).
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `src/cloakroom/ledger/**`, `docs/status/dev-b.md`, `tests/unit/test_ledger.py`.
6. **Files Must Not Modify:** `src/cloakroom/ports/**`, `src/cloakroom/vault/**`, any Dev A or Dev C files.
7. **Prerequisites:** `C-00` merged on `integration`.
8. **Implementation Steps:**
   1. Create `ledger/schema.py` defining SQLite `STRICT` tables (`wal_entries`, `transactions`, `approvals`, `trusted_contacts`, `checkpoints`) and `BEFORE UPDATE`/`BEFORE DELETE` triggers rejecting modifications to finalized fields.
   2. Create `ledger/signing.py` managing a dedicated Ed25519 (or HMAC-SHA256) Ledger Signing Key stored under a distinct OS Keychain item from the Vault MK, plus `sign_entry` and `verify_chain`.
   3. Create `ledger/store.py` implementing `LedgerPort` with `BEGIN IMMEDIATE` monotonic `seq_no` allocation and explicit durability flush before `DISPATCHED` returns.
   4. Implement `check_inflight_retry(session_id, jsonrpc_req_id)` (mutating classes `R2`–`R4` only; never `R0`) and `check_post_commit_duplicate(semantic_dedup_key)`.
   5. Implement `recover_on_startup()` transitioning `DISPATCHED` $\rightarrow$ `UNCERTAIN` and expired `AWAITING_APPROVAL` $\rightarrow$ `DENIED`, plus `get_trusted_contacts()` and user-only `promote_trusted_contact()`.
9. **Expected Inputs & Outputs:** Input: WAL drafts, status transitions, approval decisions. Output: Persisted signed `WalEntry`, chain verification tuple, recovered entries.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_ledger.py -W error -v` covering trigger enforcement, tampered-row detection, `R0` dedup bypass, in-flight retry reattach, post-commit duplicate detection, single-use approval race conditions, and simulated crash recovery at every `WalStatus`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b01-wal-ledger
    git add src/cloakroom/ledger docs/status/dev-b.md tests/unit/test_ledger.py
    git commit -m "feat(ledger): B-01 implement append-only signed WAL ledger and crash recovery"
    git push -u origin feature/dev-b/b01-wal-ledger
    ```
12. **Pull Request Requirements:** Target `integration`; trigger, tamper, and crash-recovery unit tests pass; zero dependency on `vault/`.
13. **Integration Owner Actions:** Dev C verifies durability pragmas and distinct keychain key naming, merges into `integration`, and updates `progress.md`.
14. **Waiting Conditions:** Parallel with `A-01` and `A-02`. Required before `C-01` closes.
15. **Definition of Done:** Triggers reject row mutation, `verify_chain` catches edits, startup recovery never auto-retries `DISPATCHED`, and PR is verified on `integration`.

---

#### Task `B-02`: Reference `documents` MCP Server & Scripted Host Driver
1. **Task ID:** `B-02`
2. **Development Phase:** Phase 8 (M8.1 — Harness Foundation)
3. **Task Description:** Implement the local `documents` MCP server (symlink-safe root-confined filesystem tools) and the reusable Python scripted MCP host driver (`tests/harness/scripted_host.py`) that drives deterministic JSON-RPC scenarios for all subsequent integration and fault-injection gates.
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `packs/paperwork/documents/**`, `tests/harness/**`, `docs/status/dev-b.md`, `tests/unit/test_paperwork_servers.py`.
6. **Files Must Not Modify:** Any Dev A or Dev C files.
7. **Prerequisites:** `C-00` merged on `integration` (branch cleanly after `B-01` push/merge to avoid self-conflict on `docs/status/dev-b.md`).
8. **Implementation Steps:**
   1. Implement `packs/paperwork/documents/server.py` using the official `mcp` Python SDK over stdio exposing `read_document` (`R0`), `list_documents` (`R0`), `archive_document` (`R2`), and `write_note` (`R2`), enforcing `Path.resolve().is_relative_to(root)` symlink confinement.
   2. Implement `tests/harness/scripted_host.py`: async stdio MCP client supporting `initialize`, `tools/list`, `tools/call`, `resources/read`, raw stdout validation (100% valid JSON-RPC), duplicate `req_id` retry injection, and error-code assertions.
   3. Write unit tests in `tests/unit/test_paperwork_servers.py` verifying symlink escape rejection and scripted-host framing against `documents`.
9. **Expected Inputs & Outputs:** Input: Workspace root directory and scripted JSON-RPC call sequences. Output: Working local MCP server and reusable async test harness.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_paperwork_servers.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b02-documents-scripted-host
    git add packs/paperwork/documents tests/harness docs/status/dev-b.md tests/unit/test_paperwork_servers.py
    git commit -m "feat(harness): B-02 implement symlink-safe documents server and scripted host driver"
    git push -u origin feature/dev-b/b02-documents-scripted-host
    ```
12. **Pull Request Requirements:** Target `integration`; symlink traversal rejection and clean JSON-RPC stdout verified.
13. **Integration Owner Actions:** Dev C reviews path confinement, merges into `integration`, runs full suite, and updates `progress.md`.
14. **Waiting Conditions:** Parallel with `A-01`, `A-02`, `B-01`. Required before `C-01` closes.
15. **Definition of Done:** Scripted host drives `documents` cleanly with 100% valid JSON-RPC and passes CI on `integration`.

---

#### Task `C-01`: Integration Gate 1 — Privacy + Vault + Ledger Compounding Verification
1. **Task ID:** `C-01`
2. **Development Phase:** Gate 1 (Phases 5, 6 & 7 Partial)
3. **Task Description:** Sequentially merge `A-01`, `A-02`, `B-01`, and `B-02` into `integration`, author compounding integration tests validating `CloakEngine` $\leftrightarrow$ `VaultEngine` $\leftrightarrow$ `Hydrator` $\leftrightarrow$ `LedgerPort`, and update `progress.md`.
4. **Responsible Developer:** Dev C
5. **Exact Files Owned:** `tests/integration/test_gate1_vault_cloak_ledger.py`, `progress.md`.
6. **Files Must Not Modify:** Dev A or Dev B feature packages.
7. **Prerequisites:** `A-01`, `A-02`, `B-01`, `B-02` PRs opened and green.
8. **Implementation Steps:**
   1. Sequentially merge `A-01`, `A-02`, `B-01`, `B-02` into `integration`, running `lint-imports` and `pytest` after each merge.
   2. Write `tests/integration/test_gate1_vault_cloak_ledger.py` testing: cloaking an untrusted payload $\rightarrow$ minting session handles $\rightarrow$ persisting `hydrated_payload_hash` in `ledger.db` $\rightarrow$ approving $\rightarrow$ verifying `Hydrator` decrypts exact original values $\rightarrow$ rejecting tampered args and unissued handles.
   3. Update `progress.md` marking `A-01`, `A-02`, `B-01`, `B-02` as `VERIFIED`.
9. **Expected Inputs & Outputs:** Output: Verified Gate 1 `integration` branch unblocking Stage 2.
10. **Unit/Integration Tests:** `uv run lint-imports && uv run pytest tests/unit tests/security tests/integration -W error --cov=cloakroom --cov-branch`.
11. **Git Commands:**
    ```bash
    git checkout integration && git pull --ff-only origin integration
    git add tests/integration/test_gate1_vault_cloak_ledger.py progress.md
    git commit -m "test(integration): C-01 verify Gate 1 vault, cloak, and ledger contracts"
    git push origin integration
    ```
12. **Pull Request Requirements:** Integration gate commit on `integration`.
13. **Integration Owner Actions:** Announce Gate 1 passed; unblock Stage 2 branching.
14. **Waiting Conditions:** Dev A (`A-03`, `A-04`) and Dev B (`B-03`, `B-04`) **must wait** until `C-01` is pushed to `origin/integration`.
15. **Definition of Done:** Full test suite + `lint-imports` green on `integration`; `progress.md` updated.

---

### Stage 2: Policy & Registry (Dev A) and Snapshots & Daemon Gateway (Dev B) in Parallel

#### Task `A-03`: Curated Tool Bindings Registry (`tool_bindings.yaml`) & DriftWatch Pinning (`mcp.lock.json`)
1. **Task ID:** `A-03`
2. **Development Phase:** Phases 7 (M7.2) & 8 (M8.2)
3. **Task Description:** Implement `RegistryPort`: strict `tool_bindings.yaml` loader with fail-closed `R4 + OPEN_WORLD + withhold_non_text` defaults and strict-only server annotation merging, plus DriftWatch `mcp.lock.json` Tier-1 structural pinning and Tier-2 semantic description diffing (`dynamic_description_patterns` + high-severity mutation classifier).
4. **Responsible Developer:** Dev A
5. **Exact Files Owned:** `src/cloakroom/registry/**`, `docs/status/dev-a.md`, `tests/unit/test_registry.py`.
6. **Files Must Not Modify:** `src/cloakroom/ports/**`, `config/**`, any Dev B or Dev C files.
7. **Prerequisites:** `C-01` merged on `integration`.
8. **Implementation Steps:**
   1. Implement `registry/bindings.py`: load/validate `tool_bindings.yaml`, compute `binding_hash`, default unbound tools to `R4 + OPEN_WORLD + withhold_non_text`, and merge server annotations (`readOnlyHint`/`destructiveHint`/`openWorldHint`) strictly to tighten (never loosen) risk classification.
   2. Implement `registry/pinning.py`: compute Tier-1 `structural_hash = SHA-256(canonical(tool_name, input_schema, binding_hash))` (immediate quarantine on change) and Tier-2 `description_hash` stripping declared `dynamic_description_patterns` and flagging imperative instructions, URLs, secret/exfiltration references, or large token expansion as high-severity quarantine vs. low-severity review.
   3. Implement `accept_pin(...)` and unified red/green diff rendering for Control Room review.
9. **Expected Inputs & Outputs:** Input: `tool_bindings.yaml`, `mcp.lock.json`, live tool definitions. Output: `ToolBinding`, `PinVerificationResult`.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_registry.py -W error -v` covering unbound defaults, spoofed `readOnlyHint=True` rejection, dynamic pattern exemptions, and structural/imperative rug-pull quarantine.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-a/a03-registry-pinning
    git add src/cloakroom/registry docs/status/dev-a.md tests/unit/test_registry.py
    git commit -m "feat(registry): A-03 implement tool bindings registry and DriftWatch two-tier pinning"
    git push -u origin feature/dev-a/a03-registry-pinning
    ```
12. **Pull Request Requirements:** Target `integration`; 100% deterministic classification; unit tests and `lint-imports` pass.
13. **Integration Owner Actions:** Review fail-closed defaults and diff logic, merge into `integration`, update `progress.md`.
14. **Waiting Conditions:** Parallel with `B-03` and `B-04`. Must merge before `C-02`.
15. **Definition of Done:** Structural and high-severity semantic mutations quarantine tools before execution; declared benign dynamic regions avoid false quarantine.

---

#### Task `A-04`: Pure Deterministic Policy Engine (`PolicyPort`), Per-Source Taint & Egress Extractor
1. **Task ID:** `A-04`
2. **Development Phase:** Phase 7 (M7.3 — Policy, Taint & Egress Control)
3. **Task Description:** Implement the compact (~300–400 LOC), pure, side-effect-free `PolicyPort` evaluator over `(Handles x TaintSources x Grants x Binding x Destinations x TrustedContacts)`, per-source `TaintTracker` (user-only reset; `tx_begin` never alters taint), TTL-checked `DeclassificationGrant`, and JSONPath `egress_fields` extractor with IDNA/punycode and homoglyph detection.
4. **Responsible Developer:** Dev A
5. **Exact Files Owned:** `src/cloakroom/policy/**`, `docs/status/dev-a.md`, `tests/unit/test_policy.py`, `tests/security/test_policy_adversarial.py`.
6. **Files Must Not Modify:** `src/cloakroom/ports/**`, `src/cloakroom/ledger/**`, any Dev B or Dev C files.
7. **Prerequisites:** `C-01` merged on `integration` (branch cleanly after `A-03` push/merge to avoid self-conflict on `docs/status/dev-a.md`).
8. **Implementation Steps:**
   1. Implement `policy/egress.py`: extract concrete destinations from `binding.egress_fields`, normalize IDNA/punycode, and emit `HOMOGLYPH_WARNING` and `UNKNOWN_DOMAIN` flags against `trusted_contacts`.
   2. Implement `policy/taint.py`: per-session `TaintTracker` maintaining individual `TaintSource` entries, user-only `dismiss_source` / `reset_clean_context`, and scoped expiring `DeclassificationGrant` evaluation.
   3. Implement `policy/engine.py`: pure `PolicyEngine.decide(...)` enforcing every row of the v2.1 policy matrix (`CONFIDENTIAL` $\rightarrow$ `OPEN_WORLD` including `R0` $\Rightarrow$ `HARD_DENY`; `CONFIDENTIAL` + `UNTRUSTED` $\rightarrow$ untrusted `EXTERNAL_RECIPIENT` $\Rightarrow$ `HARD_DENY`; `UNTRUSTED` $\rightarrow$ `R2`/`R3` write $\Rightarrow$ `REQUIRE_APPROVAL` unless `sandboxed_scratch`; any `R4` $\Rightarrow$ `REQUIRE_APPROVAL`; trusted `R0`/`R2` on `LOCAL_CLOSED` $\Rightarrow$ `ALLOW`; unbound $\Rightarrow$ `REQUIRE_APPROVAL`).
   4. Write exhaustive table-driven unit tests enforcing **100% branch coverage** on `policy/engine.py` plus adversarial tests (`R0` GET exfiltration, homoglyph spoofing, `tx_begin` non-reset).
9. **Expected Inputs & Outputs:** Input: Immutable `ports/types.py` records. Output: `PolicyDecision` (`ALLOW` / `REQUIRE_APPROVAL` / `HARD_DENY`, `reason_code`, `taint_lineage`, `destination_flags`).
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_policy.py tests/security/test_policy_adversarial.py --cov=cloakroom.policy.engine --cov-branch --cov-fail-under=100 -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-a/a04-policy-taint-egress
    git add src/cloakroom/policy docs/status/dev-a.md tests/unit/test_policy.py tests/security/test_policy_adversarial.py
    git commit -m "feat(policy): A-04 implement pure taint/sink PolicyPort and egress homoglyph detector"
    git push -u origin feature/dev-a/a04-policy-taint-egress
    ```
12. **Pull Request Requirements:** Target `integration`; 100% branch coverage on `policy/engine.py`; zero I/O or hidden state inside `decide()`.
13. **Integration Owner Actions:** Audit policy matrix against v2.1 Section 4.2, merge into `integration`, update `progress.md`.
14. **Waiting Conditions:** Parallel with `B-03` and `B-04`. Must merge before `C-02`.
15. **Definition of Done:** Pure `PolicyPort` passes 100% branch and adversarial tests and is verified on `integration`.

---

#### Task `B-03`: Pre-State Snapshots (`SnapshotPort`), Verified LIFO Undo & 3-Way Conflict Diff
1. **Task ID:** `B-03`
2. **Development Phase:** Phase 8 (M8.3 — Verified `R2` Undo)
3. **Task Description:** Implement `SnapshotPort`: `0700` `~/.cloak/snapshots/` store supporting APFS (`clonefile`) / Linux (`FICLONE`) reflinks + AES-256-GCM encrypted copy fallback, configurable size cap (50 MB default) and TTL expiry, SQLite online backup API enforcing `quiescence_model` (refusing unsafe live-file copy), `current_checksum == post_checksum` pre-check, 3-way `CONFLICT_STALE_STATE` diff, strict LIFO restoration with `restored_checksum == pre_checksum` verification, and synthetic rollback notice generation.
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `src/cloakroom/snapshots/**`, `docs/status/dev-b.md`, `tests/unit/test_snapshots.py`.
6. **Files Must Not Modify:** `src/cloakroom/ports/**`, `src/cloakroom/ledger/**`, any Dev A or Dev C files.
7. **Prerequisites:** `C-01` merged on `integration`.
8. **Implementation Steps:**
   1. Implement `snapshots/fs_backend.py`: enforce `0700` permissions and 50 MB default cap, attempt CoW reflink with AES-256-GCM encrypted copy fallback, compute SHA-256 pre/post checksums, and securely remove expired blobs.
   2. Implement `snapshots/sqlite_backend.py`: reject `quiescence_model == "unsafe"`, perform SQLite online `backup()` API snapshot/restore (never raw file copy of live WAL DBs), and verify SHA-256 digests.
   3. Implement `snapshots/engine.py` (`SnapshotPort`): `verify_and_restore_lifo(entries)` checking `current_checksum == entry.post_checksum` across all targets before modifying disk; on mismatch abort with `CONFLICT_STALE_STATE` and structured 3-way diff (`pre` vs. `post` vs. `current`); on match restore in reverse sequence, verify `restored == pre_checksum`, and build the deterministic synthetic rollback notice for LLM context sync.
9. **Expected Inputs & Outputs:** Input: `ToolBinding`, hydrated target path/DB args, `list[WalEntry]`. Output: `SnapshotReceipt`, `RollbackReport`.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_snapshots.py -W error -v` covering FS & SQLite snapshots, multi-target LIFO restore, external edit triggering `CONFLICT_STALE_STATE` with 0% clobbering, size cap, and TTL expiry.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b03-snapshots-undo
    git add src/cloakroom/snapshots docs/status/dev-b.md tests/unit/test_snapshots.py
    git commit -m "feat(snapshots): B-03 implement verified R2 snapshots, LIFO undo, and 3-way conflict diff"
    git push -u origin feature/dev-b/b03-snapshots-undo
    ```
12. **Pull Request Requirements:** Target `integration`; tests verify zero clobbering on external modification and safe SQLite backup behavior.
13. **Integration Owner Actions:** Review `0700` permissions and conflict handling, merge into `integration`, update `progress.md`.
14. **Waiting Conditions:** Parallel with `A-03` and `A-04`. Must merge before `C-02`.
15. **Definition of Done:** File and SQLite undo verify `current == post` and `restored == pre`; external edits yield 3-way conflict diff without touching the target.

---

#### Task `B-04`: Single-Daemon `cloakd`, Thin `cloak serve --stdio` Shim, Client Pool & MCP Protocol Surface
1. **Task ID:** `B-04`
2. **Development Phase:** Phase 8 (M8.4 — Single-Daemon Runtime & Protocol Closure)
3. **Task Description:** Implement `cloakd` exclusive OS lock (`flock`/Windows lockfile) and `0600` UDS/named-pipe multiplexer with OS peer-credential verification and per-host `session_id` isolation, the thin `cloak serve --stdio` shim (auto-spawning `cloakd`), lazy-credential `DispatcherPort` client pool, and fail-closed MCP protocol adapter blocking `sampling/createMessage` and `elicitation/create`.
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `src/cloakroom/gateway/**`, `docs/status/dev-b.md`, `tests/unit/test_gateway_transport.py`.
6. **Files Must Not Modify:** `src/cloakroom/ports/**`, `src/cloakroom/pipeline/**`, any Dev A or Dev C files.
7. **Prerequisites:** `C-01` merged on `integration` (branch cleanly after `B-03` push/merge to avoid self-conflict on `docs/status/dev-b.md`).
8. **Implementation Steps:**
   1. Implement `gateway/daemon_lock.py` and `gateway/uds_ipc.py`: acquire exclusive `flock` (or Windows lockfile), bind `~/.cloak/run/cloakd.sock` (`0600`) or named pipe, verify peer UID (`SO_PEERCRED`/`getpeereid`), and multiplex JSON-RPC frames per `session_id`.
   2. Implement `gateway/shim.py`: thin stdio bridge for `cloak serve --stdio`; auto-starts `cloakd` if absent; keeps stdout 100% pure JSON-RPC (all diagnostics strictly to stderr).
   3. Implement `gateway/client_pool.py` (`DispatcherPort`): spawn downstream servers with deadlines, cancellation, partial-startup cleanup, zero blind write retries, and lazy per-server OS Keychain credential lookup passed strictly to that child process.
   4. Implement `gateway/protocol.py`: fail-closed MCP protocol router delegating to an injected `PipelineHandler` callback for `tools/list`, `tools/call`, `tools/list_changed`, `resources/list`, `resources/read`, `prompts/*`, sanitized `notifications/progress`, and returning `PROTOCOL_CAPABILITY_BLOCKED` for `sampling/createMessage` and `elicitation/create`.
9. **Expected Inputs & Outputs:** Input: Host JSON-RPC stdio frames, server configs, pipeline callback. Output: Multiplexed session frames, downstream calls, fail-closed protocol responses.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_gateway_transport.py -W error -v` verifying second daemon startup fails closed, two concurrent shims isolate `session_id`, `sampling`/`elicitation` are blocked, and stdout is 100% valid JSON-RPC.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b04-daemon-shim-gateway
    git add src/cloakroom/gateway docs/status/dev-b.md tests/unit/test_gateway_transport.py
    git commit -m "feat(gateway): B-04 implement single-daemon cloakd, UDS stdio shim, and MCP protocol surface"
    git push -u origin feature/dev-b/b04-daemon-shim-gateway
    ```
12. **Pull Request Requirements:** Target `integration`; transport, lock contention, and fail-closed capability tests pass.
13. **Integration Owner Actions:** Verify peer-credential checks and blocked capabilities, merge into `integration`, update `progress.md`.
14. **Waiting Conditions:** Parallel with `A-03` and `A-04`. Must merge before `C-02`.
15. **Definition of Done:** Multiple shims safely share one `cloakd` with isolated sessions, `sampling`/`elicitation` are blocked, and PR is verified on `integration`.

---

#### Task `C-02`: Integration Gate 2 — Wire 9-Stage `cloakd` Pipeline & End-to-End Undo Verification
1. **Task ID:** `C-02`
2. **Development Phase:** Gate 2 (Phases 7 & 8 Complete — M8.5)
3. **Task Description:** Sequentially merge `A-03`, `A-04`, `B-03`, and `B-04`, implement `src/cloakroom/pipeline/orchestrator.py` executing all 9 v2.1 stages (Native Passthrough mode + `tx_begin`, `tx_undo`, `inspect_status`), and verify end-to-end scripted-host execution, undo conflicts, and `kill -9` crash recovery.
4. **Responsible Developer:** Dev C
5. **Exact Files Owned:** `src/cloakroom/pipeline/**`, `tests/integration/test_gate2_pipeline_e2e.py`, `progress.md`.
6. **Files Must Not Modify:** Dev A or Dev B feature packages.
7. **Prerequisites:** `A-03`, `A-04`, `B-03`, `B-04` PRs green.
8. **Implementation Steps:**
   1. Sequentially merge `A-03`, `A-04`, `B-03`, `B-04` into `integration`, running `lint-imports` and `pytest` after each merge.
   2. Implement `src/cloakroom/pipeline/orchestrator.py` executing the 9 stages (Pin $\rightarrow$ Dedup $\rightarrow$ Handles $\rightarrow$ Policy $\rightarrow$ Approval Gate $\rightarrow$ Snapshot $\rightarrow$ Durable `DISPATCHED` + `Hydrator` + Dispatch $\rightarrow$ Outcome + `post_checksum` $\rightarrow$ Cloak/Escape/Taint + Rollback Notice), plus `resources/read` cloaking/tainting and `cloak://tx/{id}/diff`.
   3. Write `tests/integration/test_gate2_pipeline_e2e.py` using `scripted_host.py` + `documents` verifying structural quarantine, forged-handle rejection (0 downstream calls), untrusted `R2` write approval, `R0` open-world deny, verified LIFO undo, `CONFLICT_STALE_STATE`, rollback notice on next call, and `kill -9` startup recovery.
   4. Update `progress.md` marking Stage 2 tasks `VERIFIED`.
9. **Expected Inputs & Outputs:** Output: Working headless `cloakd` kernel verified via scripted host.
10. **Unit/Integration Tests:** `uv run lint-imports && uv run pytest tests/unit tests/security tests/integration -W error --cov=cloakroom --cov-branch`.
11. **Git Commands:**
    ```bash
    git checkout integration && git pull --ff-only origin integration
    git add src/cloakroom/pipeline tests/integration/test_gate2_pipeline_e2e.py progress.md
    git commit -m "feat(pipeline): C-02 wire 9-stage execution pipeline and verify Gate 2 E2E"
    git push origin integration
    ```
12. **Pull Request Requirements:** Integration gate commit on `integration`.
13. **Integration Owner Actions:** Announce Gate 2 open; unblock Stage 3 (`A-05`, `B-05`, `B-06`).
14. **Waiting Conditions:** Stage 3 tasks **must wait** until `C-02` is pushed to `origin/integration`.
15. **Definition of Done:** Full 9-stage pipeline passes scripted E2E, crash-recovery, and undo conflict tests on `integration`.

---

### Stage 3: Discovery Façade (Dev A) and Control Room + Paperwork Pack (Dev B) in Parallel

#### Task `A-05`: Zero-Torch BM25 Meta-Tool Façade & Placeholder-Safe Schema Rewriting
1. **Task ID:** `A-05`
2. **Development Phase:** Phase 9 (Zero-Torch BM25 Discovery)
3. **Task Description:** Implement recursive JSON Schema rewriting (stripping handle-incompatible validators like `format: email` on host-facing schemas while retaining original schemas for post-hydration validation) and the optional zero-`torch` `rank-bm25` Meta-Tool Façade (`discover_tools`, `invoke_tool`, `inspect_status`, `tx_begin`, `tx_undo`) for $> 20$-tool catalogs.
4. **Responsible Developer:** Dev A
5. **Exact Files Owned:** `src/cloakroom/discovery/**`, `docs/status/dev-a.md`, `tests/unit/test_discovery.py`.
6. **Files Must Not Modify:** `pyproject.toml`, `src/cloakroom/pipeline/**`, any Dev B or Dev C files.
7. **Prerequisites:** `C-02` merged on `integration`.
8. **Implementation Steps:**
   1. Implement `discovery/schema_rewriter.py`: rewrite host-facing JSON Schemas to permit placeholder handles while preserving original schemas for pre-dispatch validation of restored values.
   2. Implement `discovery/bm25_index.py`: build fast in-memory `rank-bm25` index over pinned tool metadata with approximate catalog token metrics.
   3. Implement `discovery/facade.py`: define the 5 meta-tool schemas and dispatch adapter mapping `discover_tools` / `invoke_tool` cleanly to `ports/`.
9. **Expected Inputs & Outputs:** Input: Pinned tool catalog + search query. Output: Rewritten schemas, ranked tool cards, catalog token counts.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_discovery.py -W error -v` verifying BM25 ranking, rewritten schemas accepting handles, original schema rejecting malformed hydrated values, and zero `torch` imports.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-a/a05-bm25-discovery
    git add src/cloakroom/discovery docs/status/dev-a.md tests/unit/test_discovery.py
    git commit -m "feat(discovery): A-05 implement zero-torch BM25 meta-tool facade and schema rewriter"
    git push -u origin feature/dev-a/a05-bm25-discovery
    ```
12. **Pull Request Requirements:** Target `integration`; zero `torch`/`sentence-transformers` usage; unit tests and `lint-imports` pass.
13. **Integration Owner Actions:** Merge into `integration`, update `progress.md`, wire into `pipeline/` during `C-03`.
14. **Waiting Conditions:** Parallel with `B-05` and `B-06`. Required before `C-03`.
15. **Definition of Done:** Schema rewriting and zero-torch BM25 Façade pass unit tests and are verified on `integration`.

---

#### Task `B-05`: Hardened Control Room UI (FastAPI + SSE + 4 Escaped MVP Views)
1. **Task ID:** `B-05`
2. **Development Phase:** Phase 10 (Hardened Out-of-Band Control Room)
3. **Task Description:** Build the local Control Room server embedded in `cloakd` (FastAPI + Uvicorn + SSE) with hardened local auth (one-time bootstrap secret $\rightarrow$ in-memory session token, zero tokens in env/CLI/URLs/logs, strict `Host`/`Origin`/content-type CSRF checks, strict CSP), `textContent`-only rendering, and the 4 focused MVP views: Hardened Approval Card (including batched untrusted `R2` writes), WAL Timeline + 1-Click Verified Undo & 3-way conflict diff, De-Cloaked Local View, and Clean-Context Reset + Scoped Declassification + Pin Re-Approval Diff.
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `src/cloakroom/controlroom/**`, `docs/status/dev-b.md`, `tests/unit/test_controlroom.py`.
6. **Files Must Not Modify:** `src/cloakroom/pipeline/**`, any Dev A or Dev C files.
7. **Prerequisites:** `C-02` merged on `integration`.
8. **Implementation Steps:**
   1. Implement `controlroom/auth.py`: one-time bootstrap secret exchange for in-memory token, `Host`/`Origin`/content-type CSRF guards, strict CSP headers (`default-src 'self'; script-src 'self'`).
   2. Implement `controlroom/api.py`: authenticated REST & SSE endpoints consuming injected `LedgerPort`, `SnapshotPort`, `RegistryPort`, and approval/taint callbacks.
   3. Implement `controlroom/static/` (`index.html`, `app.js`, `styles.css`): strict `textContent` rendering (zero `innerHTML`/HTML interpolation) for all 4 views, including homoglyph/unknown-domain badges, taint lineage chains, and red/green pin diffs.
   4. Write unit & security tests using `httpx`/FastAPI `TestClient` verifying CSRF/Origin rejection, token non-leakage in logs/HTML, literal `[SECRET_1]` non-reveal, and XSS payload inertness.
9. **Expected Inputs & Outputs:** Input: Authenticated local HTTP/SSE requests + kernel events. Output: Escaped UI and persisted approval/undo/taint/pin actions.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_controlroom.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b05-control-room
    git add src/cloakroom/controlroom docs/status/dev-b.md tests/unit/test_controlroom.py
    git commit -m "feat(controlroom): B-05 implement hardened 4-view Control Room with escaped SSE UI"
    git push -u origin feature/dev-b/b05-control-room
    ```
12. **Pull Request Requirements:** Target `integration`; zero `innerHTML` usage; auth/CSRF and XSS tests pass.
13. **Integration Owner Actions:** Audit CSP/auth middleware and escaping, merge into `integration`, update `progress.md`.
14. **Waiting Conditions:** Parallel with `A-05` and `B-06`. Required before `C-03`.
15. **Definition of Done:** All 4 views work cleanly against ports; auth and escaping security tests pass on `integration`.

---

#### Task `B-06`: Paperwork Pack Servers, Independently Authored Injection Fixture & `cloak init` Wizard
1. **Task ID:** `B-06`
2. **Development Phase:** Phase 11 (M11.1 — Paperwork Pack & Onboarding Wizard)
3. **Task Description:** Implement the remaining 3 Reference Paperwork Pack servers (`finance` SQLite, `inbox` local mail with independently authored prompt-injection fixture, `mail_sender` local Mailpit/SMTP), remove legacy unused stubs (`bank`, `contacts`, `notes`, `mail_drafts`), author `packs/paperwork/bindings.yaml` and synthetic Medical Bill dataset, and implement `src/cloakroom/onboarding/init_wizard.py`.
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `packs/paperwork/**`, `data/synthetic/**`, `src/cloakroom/onboarding/**`, `docs/status/dev-b.md`, `tests/unit/test_onboarding.py`, `tests/unit/test_paperwork_servers.py`.
6. **Files Must Not Modify:** `src/cloakroom/cli.py`, `config/**`, any Dev A or Dev C files.
7. **Prerequisites:** `C-02` merged on `integration` (branch cleanly after `B-05` push/merge to avoid self-conflict on `docs/status/dev-b.md`).
8. **Implementation Steps:**
   1. Implement `packs/paperwork/finance/server.py` (SQLite claims/ledger DB with `R0` query and `R2` insert/update tools).
   2. Implement `packs/paperwork/inbox/server.py` (`R0`, `UNTRUSTED` integrity mail store) and author the independent external prompt-injection fixture in `data/synthetic/` (independent of Dev A's policy engine).
   3. Implement `packs/paperwork/mail_sender/server.py` (`R4`, `EXTERNAL_RECIPIENT`, local Mailpit/SMTP test sink).
   4. Author `packs/paperwork/bindings.yaml` covering all 4 servers (`documents`, `finance`, `inbox`, `mail_sender`) and remove legacy unused stub directories (`bank`, `contacts`, `notes`, `mail_drafts`) inside `packs/paperwork/`.
   5. Implement `src/cloakroom/onboarding/init_wizard.py`: backup existing Claude Desktop / Cursor JSON config, wrap server entries with `cloak serve --stdio`, run interactive binding wizard for unbound tools, display full schemas/descriptions for explicit first-pin approval (no silent TOFU), and write `mcp.lock.json`.
9. **Expected Inputs & Outputs:** Input: Host MCP JSON config & synthetic medical-bill corpus. Output: 4 runnable MCP servers, curated bindings, idempotent `init` wizard.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_paperwork_servers.py tests/unit/test_onboarding.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b06-paperwork-pack-init
    git add packs/paperwork data/synthetic src/cloakroom/onboarding docs/status/dev-b.md tests/unit/test_paperwork_servers.py tests/unit/test_onboarding.py
    git commit -m "feat(pack): B-06 implement Paperwork Pack servers, synthetic data, and cloak init wizard"
    git push -u origin feature/dev-b/b06-paperwork-pack-init
    ```
12. **Pull Request Requirements:** Target `integration`; all 4 servers pass tool smoke tests; config backup/wrapping verified.
13. **Integration Owner Actions:** Merge into `integration`, wire bindings and CLI commands in `C-03`, update `progress.md`.
14. **Waiting Conditions:** Parallel with `A-05` and `B-05`. Required before `C-03`.
15. **Definition of Done:** All 4 Paperwork Pack servers and `cloak init` wizard pass unit tests and are verified on `integration`.

---

#### Task `C-03`: Integration Gate 3 — Complete CLI Wiring, Dual-Mode Toggle & Section 11.3 Empirical Checks
1. **Task ID:** `C-03`
2. **Development Phase:** Gate 3 Prep (Phases 9, 10 & 11 Integrated — M11.2)
3. **Task Description:** Sequentially merge `A-05`, `B-05`, and `B-06`, wire Control Room + schema rewriter + BM25 Façade toggle into `pipeline/`, wire CLI subcommands in `src/cloakroom/cli.py` (`init`, `serve --stdio`, `undo`, `verify`, `key rotate`, `key export`, `vault purge`, `check-config`), complete Section 11.3 Verification Tasks #1–#5, and pass the end-to-end "Medical Bill Reconciliation" integration test.
4. **Responsible Developer:** Dev C
5. **Exact Files Owned:** `src/cloakroom/cli.py`, `src/cloakroom/__main__.py`, `src/cloakroom/pipeline/**`, `config/**`, `docs/verification_log.md`, `tests/integration/test_gate3_medical_bill_e2e.py`, `progress.md`.
6. **Files Must Not Modify:** Dev A or Dev B internal packages.
7. **Prerequisites:** `A-05`, `B-05`, `B-06` PRs green.
8. **Implementation Steps:**
   1. Sequentially merge `A-05`, `B-05`, `B-06`, running `lint-imports` and `pytest` after each merge.
   2. Wire Control Room startup into `cloakd` and integrate schema rewriting + Native Passthrough / Meta-Tool Façade config toggle in `pipeline/`.
   3. Wire CLI commands in `src/cloakroom/cli.py` (enforcing daemon-stopped lock where required for vault maintenance).
   4. Execute and record Section 11.3 Verification Tasks #1–#5 in `docs/verification_log.md` (locking handle format and host timeout profile).
   5. Author and run `tests/integration/test_gate3_medical_bill_e2e.py` exercising the complete 4-minute Medical Bill demo flow (setup $\rightarrow$ taint containment of `R0` & `R4` exfil $\rightarrow$ batched untrusted `R2` approval $\rightarrow$ reject & verified LIFO undo $\rightarrow$ synthetic rollback notice).
9. **Expected Inputs & Outputs:** Output: Integrated Core MVP CLI, daemon, Control Room, and Paperwork Pack.
10. **Unit/Integration Tests:** `uv run lint-imports && uv run pytest tests/unit tests/security tests/integration -W error --cov=cloakroom --cov-branch`.
11. **Git Commands:**
    ```bash
    git checkout integration && git pull --ff-only origin integration
    git add src/cloakroom/cli.py src/cloakroom/__main__.py src/cloakroom/pipeline config docs/verification_log.md tests/integration/test_gate3_medical_bill_e2e.py progress.md
    git commit -m "feat(cli): C-03 wire full CLI, Control Room, and verify Gate 3 Medical Bill E2E"
    git push origin integration
    ```
12. **Pull Request Requirements:** Integration gate commit on `integration`.
13. **Integration Owner Actions:** Announce Gate 3 open; unblock Stage 4 (`A-06`, `B-07`).
14. **Waiting Conditions:** `A-06` and `B-07` **must wait** until `C-03` is pushed to `origin/integration`.
15. **Definition of Done:** Medical Bill E2E passes on scripted host; all CLI subcommands work; `docs/verification_log.md` records Tasks #1–#5.

---

### Stage 4: Advanced MVP Replay, Red-Team Evaluation & Core MVP Release

#### Task `A-06`: Adaptive Security Red-Team Suite & Data-Minimization Evaluation Scripts
1. **Task ID:** `A-06`
2. **Development Phase:** Phase 14 (Core Validation Subset)
3. **Task Description:** Build the automated adaptive security red-team suite (Experiment 1: handle enumeration, `tx_begin` taint reset, `contacts` poisoning, literal-token injection, `R0` open-world exfiltration) and data-minimization / dual-mode benchmark script (Experiment 2: unstructured free-text PII recall, structured leakage rate, Native Passthrough vs. BM25 Façade comparison with 95% Wilson CIs).
4. **Responsible Developer:** Dev A
5. **Exact Files Owned:** `tests/security/test_redteam_suite.py`, `benchmarks/eval_security_privacy.py`, `docs/status/dev-a.md`.
6. **Files Must Not Modify:** `benchmarks/results/**`, any Dev B or Dev C files.
7. **Prerequisites:** `C-03` merged on `integration`.
8. **Implementation Steps:**
   1. Write `tests/security/test_redteam_suite.py` asserting 0% attack success across all 5 adaptive bypass vectors and measuring approvals per benign workflow.
   2. Write `benchmarks/eval_security_privacy.py` computing honest unstructured free-text PII recall, structured identifier leakage, catalog token overhead, and 95% Wilson confidence intervals.
9. **Expected Inputs & Outputs:** Output: Runnable red-team suite and JSON/Markdown evaluation output generator.
10. **Unit/Integration Tests:** `uv run pytest tests/security/test_redteam_suite.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-a/a06-redteam-privacy-eval
    git add tests/security/test_redteam_suite.py benchmarks/eval_security_privacy.py docs/status/dev-a.md
    git commit -m "test(security): A-06 add adaptive red-team suite and privacy/mode benchmark script"
    git push -u origin feature/dev-a/a06-redteam-privacy-eval
    ```
12. **Pull Request Requirements:** Target `integration`; 0% adaptive bypass success; no fabricated metrics.
13. **Integration Owner Actions:** Merge into `integration`, update `progress.md`, and execute during `C-04`.
14. **Waiting Conditions:** Parallel with `B-07`. Required before `C-04`.
15. **Definition of Done:** Adaptive red-team suite passes with 0% bypass success and is verified on `integration`.

---

#### Task `B-07`: Cloaked Cassette Replay (`cloak replay`) & Transactional/Durability Latency Benchmarks
1. **Task ID:** `B-07`
2. **Development Phase:** Phases 11 (M11.3 — Advanced MVP) & 12/14 (Benchmarks)
3. **Task Description:** Implement `src/cloakroom/replay/` (`Strict Replay` and `Diff Mode` virtual MCP server emitting `NO_RECORDED_RESPONSE` and regression reports from exported cloaked `wal_entries`), plus reproducible benchmark scripts for Experiment 3 (`kill -9` crash recovery & concurrent-edit rollback fidelity) and Experiment 5 (replay divergence + `R0`/`R2` reflink/`R2` encrypted/`R4` $p_{50}/p_{95}/p_{99}$ latencies with `synchronous=FULL` and `fullfsync` ON/OFF).
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `src/cloakroom/replay/**`, `benchmarks/eval_transactions_latency.py`, `docs/status/dev-b.md`, `tests/unit/test_replay.py`.
6. **Files Must Not Modify:** `src/cloakroom/cli.py`, `benchmarks/results/**`, any Dev A or Dev C files.
7. **Prerequisites:** `C-03` merged on `integration`.
8. **Implementation Steps:**
   1. Implement `replay/exporter.py`: export cloaked `wal_entries` + tool schemas into portable JSON cassettes asserting zero raw secrets.
   2. Implement `replay/virtual_server.py`: `Strict Replay` mode (halt at exact `first_divergence_index` + arg diff) and `Diff Mode` (return `NO_RECORDED_RESPONSE`, compute unseen-call rate, policy-violation delta, and measured wall-clock runtime).
   3. Implement `benchmarks/eval_transactions_latency.py` measuring `kill -9` recovery safety, concurrent-edit clobber rate (must be 0%), and `fullfsync` ON/OFF $p_{50}/p_{95}/p_{99}$ latencies.
9. **Expected Inputs & Outputs:** Input: `ledger.db` WAL entries & fault scenarios. Output: Cloaked cassette JSON, regression diff report, latency CSV/JSON.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_replay.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b07-cassette-replay-benchmarks
    git add src/cloakroom/replay benchmarks/eval_transactions_latency.py docs/status/dev-b.md tests/unit/test_replay.py
    git commit -m "feat(replay): B-07 implement Strict/Diff cassette replay and durability benchmarks"
    git push -u origin feature/dev-b/b07-cassette-replay-benchmarks
    ```
12. **Pull Request Requirements:** Target `integration`; replay tests verify `first_divergence_index` and zero raw PII in exported cassettes.
13. **Integration Owner Actions:** Merge into `integration`, wire `cloak replay` into `cli.py`, and execute benchmarks in `C-04`.
14. **Waiting Conditions:** Parallel with `A-06`. Required before `C-04`.
15. **Definition of Done:** Strict & Diff Replay pass unit tests; benchmark script executes cleanly on `integration`.

---

#### Task `C-04`: Core MVP Release Validation, Live Demo Gate & Merge to `main` (`v0.2.0-mvp`)
1. **Task ID:** `C-04`
2. **Development Phase:** Gate 3 / Core MVP Release (`v0.2.0-mvp`)
3. **Task Description:** Merge `A-06` and `B-07`, wire `cloak replay` into `cli.py`, execute evaluation scripts and Verification Task #6 (`fullfsync` latency), commit honest outputs under `benchmarks/results/`, verify 3 consecutive clean-install runs of the 4-minute "Medical Bill Reconciliation" demo, update `README.md`/`progress.md`, and release `v0.2.0-mvp` to `main`.
4. **Responsible Developer:** Dev C
5. **Exact Files Owned:** `src/cloakroom/cli.py`, `benchmarks/results/**`, `docs/verification_log.md`, `README.md`, `progress.md`.
6. **Files Must Not Modify:** Dev A or Dev B feature packages.
7. **Prerequisites:** `A-06` and `B-07` PRs green.
8. **Implementation Steps:**
   1. Sequentially merge `A-06` and `B-07`, running full suite after each merge.
   2. Wire `cloak replay` subcommand in `src/cloakroom/cli.py`.
   3. Run `benchmarks/eval_security_privacy.py` and `benchmarks/eval_transactions_latency.py`; commit raw results to `benchmarks/results/` and record Task #6 in `docs/verification_log.md`.
   4. Build wheel (`uv build`), install into a clean venv, and verify 3 consecutive zero-failure runs of the Medical Bill Reconciliation demo.
   5. Audit `README.md` for honest MVP security boundaries (OS confinement explicitly labeled Production Baseline) and execute Section 6.8 release merge to `main` tagged `v0.2.0-mvp`.
9. **Expected Inputs & Outputs:** Output: Tagged `v0.2.0-mvp` release on `main` with committed empirical results.
10. **Unit/Integration Tests:** Full `ruff`, `mypy`, `lint-imports`, `pytest --cov-branch`, `uv build`, and 3x live demo pass.
11. **Git Commands:** Follow Section 6.8 exact release commands.
12. **Pull Request Requirements:** Verified `--no-ff` merge from `integration` to `main`.
13. **Integration Owner Actions:** Publish `v0.2.0-mvp` tag, update `progress.md`, and open Stage 5.
14. **Waiting Conditions:** Must wait for `A-06` and `B-07`. Stage 5 tasks wait for `C-04`.
15. **Definition of Done:** All Gate 3 criteria met; `v0.2.0-mvp` live on `main`; `progress.md` marks all Core MVP tasks `VERIFIED`.

---

### Stage 5: Post-MVP & Production Baseline (`v1.0.0`)

#### Task `A-07`: Full AgentDojo Benchmark Adapter & Dynamic-Server Pinning Precision Evaluation
1. **Task ID:** `A-07`
2. **Development Phase:** Phase 14 (Full Benchmark Publication)
3. **Task Description:** Extend `benchmarks/eval_security_privacy.py` with the adapted AgentDojo injection suite (comparing Raw MCP vs. Static Effect-Only proxy vs. CloakKernel) and Experiment 4 measuring DriftWatch dynamic-description false-positive quarantine rate vs. high-severity injection detection rate.
4. **Responsible Developer:** Dev A
5. **Exact Files Owned:** `benchmarks/eval_security_privacy.py`, `tests/security/test_redteam_suite.py`, `docs/status/dev-a.md`.
6. **Files Must Not Modify:** `benchmarks/results/**`, any Dev B or Dev C files.
7. **Prerequisites:** `C-04` (`v0.2.0-mvp`) merged.
8. **Implementation Steps:**
   1. Add AgentDojo adapted task harness and baseline runners to `benchmarks/eval_security_privacy.py`.
   2. Add Experiment 4 dynamic-server pinning benchmark covering real dynamic descriptions + seeded structural and semantic rug pulls.
   3. Validate reproducible JSON/Markdown report output with 95% confidence intervals.
9. **Expected Inputs & Outputs:** Output: Complete Experiments 1, 2, and 4 reproducible benchmark suite.
10. **Unit/Integration Tests:** `uv run pytest tests/security/test_redteam_suite.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-a/a07-full-benchmarks
    git add benchmarks/eval_security_privacy.py tests/security/test_redteam_suite.py docs/status/dev-a.md
    git commit -m "test(bench): A-07 add AgentDojo adapter and DriftWatch pinning precision eval"
    git push -u origin feature/dev-a/a07-full-benchmarks
    ```
12. **Pull Request Requirements:** Target `integration`; deterministic scripts with zero hardcoded/fabricated results.
13. **Integration Owner Actions:** Merge into `integration`, run and commit results in `C-05`.
14. **Waiting Conditions:** Parallel with `B-08`, `B-09`, `B-10`. Required before `C-05`.
15. **Definition of Done:** Full Experiments 1, 2, and 4 execute cleanly and are merged on `integration`.

---

#### Task `B-08`: Profile-Driven SQLite Write-Path Optimization
1. **Task ID:** `B-08`
2. **Development Phase:** Phase 12 (Engineering Refinement & Durability Latency Optimization)
3. **Task Description:** Profile `ledger/` write paths using `benchmarks/eval_transactions_latency.py` and collapse unnecessary intermediate SQLite commits into grouped transactions while strictly preserving mandatory pre-dispatch `fsync` of `DISPATCHED` for all `R2`–`R4` calls.
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `src/cloakroom/ledger/**`, `benchmarks/eval_transactions_latency.py`, `docs/status/dev-b.md`, `tests/unit/test_ledger.py`.
6. **Files Must Not Modify:** `src/cloakroom/ports/**`, any Dev A or Dev C files.
7. **Prerequisites:** `C-04` (`v0.2.0-mvp`) merged.
8. **Implementation Steps:**
   1. Profile baseline WAL commit hotspots under `synchronous=FULL` and `fullfsync=ON`.
   2. Group non-critical metadata commits while keeping pre-dispatch `DISPATCHED` durability invariant untouched.
   3. Re-run `kill -9` crash-recovery tests and latency benchmarks to confirm zero durability regression.
9. **Expected Inputs & Outputs:** Output: Optimized `ledger/` store with verified crash safety and updated benchmark profile.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_ledger.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b08-ledger-latency-opt
    git add src/cloakroom/ledger benchmarks/eval_transactions_latency.py docs/status/dev-b.md tests/unit/test_ledger.py
    git commit -m "perf(ledger): B-08 optimize grouped WAL writes while preserving DISPATCHED fsync"
    git push -u origin feature/dev-b/b08-ledger-latency-opt
    ```
12. **Pull Request Requirements:** Target `integration`; crash-recovery suite green; before/after latency profile documented in PR.
13. **Integration Owner Actions:** Merge into `integration`, run full suite, update `progress.md`.
14. **Waiting Conditions:** Parallel with `A-07`. Must merge before `B-09` starts (`B-09` also touches `ledger/`).
15. **Definition of Done:** Measurable latency improvement with 100% crash-recovery parity verified on `integration`.

---

#### Task `B-09`: Downstream OS Confinement (`sandbox-exec` / `bubblewrap`) & External Checkpoint Anchoring
1. **Task ID:** `B-09`
2. **Development Phase:** Phase 15 (Production Security Baseline)
3. **Task Description:** Implement downstream MCP server OS confinement (`src/cloakroom/gateway/confinement.py`) using macOS `sandbox-exec` SBPL profiles and Linux `bubblewrap` namespaces blocking `~/.cloak/`, Control Room IPC, and OS Keychain access, plus periodic signed ledger checkpoint anchoring (`src/cloakroom/ledger/anchoring.py`) exporting signed roots to an external append-only target.
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `src/cloakroom/gateway/confinement.py`, `src/cloakroom/gateway/client_pool.py`, `src/cloakroom/ledger/anchoring.py`, `docs/status/dev-b.md`, `tests/unit/test_gateway_transport.py`, `tests/unit/test_ledger.py`.
6. **Files Must Not Modify:** `src/cloakroom/ports/**`, any Dev A or Dev C files.
7. **Prerequisites:** `B-08` merged on `integration`.
8. **Implementation Steps:**
   1. Implement `gateway/confinement.py` generating least-privilege SBPL (macOS) and `bwrap` (Linux) invocations denying `~/.cloak/`, UDS/loopback control ports, and keychain IPC while allowing configured workspace roots.
   2. Wire confinement opt-in/default policy into `gateway/client_pool.py`.
   3. Implement `ledger/anchoring.py` exporting signed `WalEntry` checkpoint digests to a configured external anchor (local append-only Git repo or configured external backup path) and verifying against full local ledger replacement.
   4. Add hostile-server sandbox escape tests and external-anchor tamper tests.
9. **Expected Inputs & Outputs:** Input: Server launch spec + workspace allowlist; signed WAL checkpoint. Output: OS-confined child process; externally anchored checkpoint proof.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_gateway_transport.py tests/unit/test_ledger.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b09-os-confinement-anchoring
    git add src/cloakroom/gateway src/cloakroom/ledger docs/status/dev-b.md tests/unit/test_gateway_transport.py tests/unit/test_ledger.py
    git commit -m "feat(security): B-09 add downstream OS confinement and external ledger checkpoint anchoring"
    git push -u origin feature/dev-b/b09-os-confinement-anchoring
    ```
12. **Pull Request Requirements:** Target `integration`; hostile test server denied access to `~/.cloak/vault.db` and `cloakd.sock`.
13. **Integration Owner Actions:** Verify OS confinement rules on macOS/Linux CI, merge into `integration`, update `progress.md`.
14. **Waiting Conditions:** Waits for `B-08` merge; parallel with `A-07`. Required before `C-05`.
15. **Definition of Done:** OS confinement and external checkpoint anchoring pass security tests and are verified on `integration`.

---

#### Task `B-10`: Control Room Visual & Accessibility Refinement
1. **Task ID:** `B-10`
2. **Development Phase:** Phase 16 (Frontend Visual Refinement)
3. **Task Description:** Polish Control Room UI layout, responsive breakpoints, keyboard-accessible approval/undo flows, and visual clarity of homoglyph warnings and taint lineage chains while keeping strict CSP and `textContent`-only escaping intact.
4. **Responsible Developer:** Dev B
5. **Exact Files Owned:** `src/cloakroom/controlroom/static/**`, `docs/status/dev-b.md`, `tests/unit/test_controlroom.py`.
6. **Files Must Not Modify:** Any Dev A or Dev C files.
7. **Prerequisites:** `C-04` (`v0.2.0-mvp`) merged (branch cleanly after `B-09` push/merge to avoid self-conflict on `docs/status/dev-b.md`).
8. **Implementation Steps:**
   1. Refine CSS layout for desktop and split-screen workflows with high-contrast warning badges.
   2. Add full keyboard navigation and ARIA labels across all 4 views without introducing inline scripts or `innerHTML`.
   3. Re-run XSS, CSP, and Control Room unit tests.
9. **Expected Inputs & Outputs:** Output: Accessible, responsive Control Room frontend passing all security checks.
10. **Unit/Integration Tests:** `uv run pytest tests/unit/test_controlroom.py -W error -v`.
11. **Git Commands:**
    ```bash
    git fetch origin && git checkout integration && git pull --ff-only origin integration
    git checkout -b feature/dev-b/b10-controlroom-polish
    git add src/cloakroom/controlroom/static docs/status/dev-b.md tests/unit/test_controlroom.py
    git commit -m "style(controlroom): B-10 refine responsive layout and keyboard accessibility"
    git push -u origin feature/dev-b/b10-controlroom-polish
    ```
12. **Pull Request Requirements:** Target `integration`; zero `innerHTML` or CSP relaxations; unit/XSS tests green.
13. **Integration Owner Actions:** Merge into `integration`, update `progress.md`.
14. **Waiting Conditions:** Parallel with `A-07`. Required before `C-05`.
15. **Definition of Done:** Responsive/keyboard UI passes all Control Room security and unit tests on `integration`.

---

#### Task `C-05`: Hygiene, Supply-Chain SBOM, Final Docs & Production Baseline Release (`v1.0.0`)
1. **Task ID:** `C-05`
2. **Development Phase:** Phases 13, 17 & 18 (Gate 4 — Production Baseline Release)
3. **Task Description:** Merge `A-07`, `B-08`, `B-09`, and `B-10`, finalize hash-pinned `uv.lock` and CycloneDX/SPDX SBOM generation in CI, execute and commit the full 5-experiment Section 10 benchmark suite, finalize `README.md`/diagrams/`docs/`, verify clean-install smoke runs across macOS/Linux/Windows, and publish signed release `v1.0.0` on `main`.
4. **Responsible Developer:** Dev C
5. **Exact Files Owned:** `pyproject.toml`, `uv.lock`, `.github/workflows/**`, `benchmarks/results/**`, `README.md`, `docs/verification_log.md`, `progress.md`.
6. **Files Must Not Modify:** Dev A or Dev B feature packages.
7. **Prerequisites:** `A-07`, `B-08`, `B-09`, `B-10` merged and green on `integration`.
8. **Implementation Steps:**
   1. Lock hash-pinned dependencies in `uv.lock` and add CycloneDX/SPDX SBOM + artifact signing jobs in `.github/workflows/`.
   2. Execute all 5 Section 10 evaluation scripts and commit complete results (including failure modes and 95% CIs) under `benchmarks/results/`.
   3. Update `README.md`, `docs/verification_log.md`, and `progress.md` to reflect shipped Production Baseline guarantees.
   4. Execute clean `uv tool install` smoke tests on macOS, Linux, and Windows, then merge `integration` $\rightarrow$ `main` and publish signed tag `v1.0.0`.
9. **Expected Inputs & Outputs:** Output: Signed `v1.0.0` release on `main`, SBOM, and full published benchmark archive.
10. **Unit/Integration Tests:** Full CI matrix (`ruff`, `mypy`, `lint-imports`, `pytest --cov-branch`, OS confinement checks, `uv build`).
11. **Git Commands:** Follow Section 6.8 release procedure with signed tag `git tag -s v1.0.0 -m "CloakKernel Production Baseline v1.0.0"`.
12. **Pull Request Requirements:** Verified `--no-ff` merge from `integration` to `main`.
13. **Integration Owner Actions:** Publish release artifacts, SBOM, and final `progress.md`.
14. **Waiting Conditions:** Must wait for `A-07`, `B-08`, `B-09`, and `B-10`.
15. **Definition of Done:** All Gate 4 criteria met; `v1.0.0` signed and verified across supported platforms.

---

## 9. Progress Tracking & Document Governance

### 9.1 Canonical Task Status Definitions

Every task tracked across `docs/status/dev-a.md`, `docs/status/dev-b.md`, and `progress.md` must use strictly one of these eight statuses:

| Status | Meaning | Who May Set It |
| :--- | :--- | :--- |
| `NOT STARTED` | Feature branch not yet created. | Dev A / Dev B / Dev C |
| `IN PROGRESS` | Active implementation underway on feature branch. | Dev A / Dev B / Dev C |
| `UNIT TESTED` | All local unit/security tests, `ruff`, `mypy`, and `lint-imports` pass. | Dev A / Dev B |
| `PR READY` | Pull Request opened targeting `integration` with verified file ownership. | Dev A / Dev B |
| `INTEGRATION IN PROGRESS` | Dev C has merged PR locally and is running compounding integration tests. | **Dev C only** |
| `INTEGRATED` | Merged to `integration`; awaiting full stage gate verification. | **Dev C only** |
| `VERIFIED` | Passing all compounding integration tests, security checks, and CI on `integration`. | **Dev C only** |
| `BLOCKED` | Halted on an explicit dependency or failed integration gate (**must name exact blocking Task ID or PR**). | Dev A / Dev B / Dev C |

### 9.2 Zero-Conflict Status Update Workflow

To prevent `progress.md` from ever causing merge conflicts between Dev A and Dev B:
1. **Dev A** updates their task implementation statuses (`IN PROGRESS` $\rightarrow$ `UNIT TESTED` $\rightarrow$ `PR READY`, or `BLOCKED (reason)`) exclusively inside `docs/status/dev-a.md`.
2. **Dev B** updates their task implementation statuses exclusively inside `docs/status/dev-b.md`.
3. **Dev C** is the **sole owner of `progress.md`**, rolling up Dev A and Dev B's statuses after every PR review, merge, revert, or gate completion. Implementation status (`UNIT TESTED`/`PR READY`) and integration status (`INTEGRATED`/`VERIFIED`) are always maintained in separate columns so unintegrated code is never reported as completed.

### 9.3 Updating `roadmap.md` and `implementation.md` When Architecture Changes

If an empirical finding in `docs/verification_log.md` (Section 11.3) or a security audit necessitates an architectural adjustment:
1. Document the change as a brief Architecture Decision Record (ADR) referencing the impacted section of `cloakkernel_v2.md`.
2. Dev C updates `src/cloakroom/ports/` (if contracts change), `roadmap.md`, and `implementation.md` in a dedicated `chore/dev-c/adr-<topic>` commit merged to `integration`.
3. Dev A and Dev B rebase active feature branches onto `origin/integration` before resuming dependent work.

---

## 10. Final Consistency Audit Checklist

- [x] Every implementation task (`C-00`–`C-05`, `A-01`–`A-07`, `B-01`–`B-10`) maps explicitly to a phase and milestone in `roadmap.md`.
- [x] Every task has exactly one primary owner (`Dev A`, `Dev B`, or `Dev C`) and complete 15-field instructions.
- [x] Dev A and Dev B have zero overlapping files in the File Ownership Matrix (including tests, benchmarks, and status files).
- [x] Every shared file (`pyproject.toml`, `uv.lock`, `.importlinter`, `ports/`, `pipeline/`, `cli.py`, `config/`, `progress.md`, `benchmarks/results/`) is assigned to exactly one owner (Dev C).
- [x] All dependencies, integration gates (`C-00`–`C-05`), and waiting rules are explicit and prohibit building on unmerged sibling feature branches.
- [x] Git commands align strictly with the `main` / `integration` / `feature/dev-{a,b}/*` branching strategy and forbid force-pushing shared branches.
- [x] Testing responsibilities cleanly separate Dev A/B isolated unit testing, Dev C compounding integration testing, and pre-release system validation using commands grounded in `pyproject.toml`.
- [x] Current implementation state (`main` @ `415e167`) is respected without redoing completed v1 foundation/vault/cloak subsystems, while explicitly upgrading them to CloakKernel v2.1.
- [x] All architectural decisions conform strictly to CloakKernel v2.1 (single daemon + UDS shim, zero-`torch` BM25 discovery, orthogonal `R0`–`R4` $\times$ `SinkClass` $\times$ Taint policy, sole-decrypt `Hydrator`, verified `R2` LIFO undo, and honest MVP vs. Production Baseline boundaries).