# CloakKernel — Architecture & Source of Truth

**Status:** Authoritative Engineering Specification (v2.1 — Consolidated)  
**Scope:** Local-first transactional execution, approval-gated write control, taint-aware policy enforcement, and data minimization for unmodified Model Context Protocol (MCP) hosts.

---

## 1. Executive Overview & Product Identity

* **Name:** **CloakKernel**
* **Headline Value Proposition:** **Undoable, approval-gated agent writes on local files and databases—backed by taint-aware policy enforcement and local data minimization—for unmodified MCP hosts.**
* **Technical Thesis:**
  > *An untrusted probabilistic LLM cannot be secured or made reliable solely by prompt instructions. By routing every MCP tool call through a single local deterministic daemon (`cloakd`) backed by a **curated per-tool effect & sink registry**, **session-bound provenance handles**, and a **crash-safe Write-Ahead Effect Ledger (WAL)** with verified pre-state snapshots, CloakKernel delivers verifiable rollback for local mutations, deterministic policy enforcement on gated MCP flows, and local data minimization without modifying MCP host or server code.*

### Primary User & Adoption Wedge
* **Validated Early Adopter Segment:** Developers and technical power users running cloud-hosted MCP clients (Claude Desktop, Cursor, Windsurf, agent CLIs) against local filesystems, SQLite databases, and personal/project workspaces who want reliable undo, blast-radius limits, and trustworthy human-in-the-loop approvals across multiple AI hosts.
* **Commercial / Team Expansion:** Engineering teams building vertical AI agents (fintech, legal, operations, internal developer workflows) that embed CloakKernel as a standardized local/edge sidecar paired with a centralized policy and registry control plane.
* **Differentiation from Host-Native Checkpoints & Permission Hooks:** Host-native hooks (e.g., workspace checkpoints or per-tool prompts inside one vendor's IDE) are vendor-locked, blind to cross-tool data provenance, and unable to coordinate rollback across heterogeneous MCP servers. CloakKernel provides **cross-host portability** (one local daemon shared by Claude Desktop, Cursor, and CLI agents), **taint- and sink-aware policy** (catching data exfiltration even via read-only tools), and **cross-server transactional undo**.
* **Honest Friction & Maintenance Trade-Offs:** Cloud-LLM users adopting CloakKernel trade some convenience for control: chat prose inside unmodified hosts displays pseudonym handles (resolved locally in the Control Room), untrusted-context writes require approval, and accurate snapshotting/classification requires per-tool metadata bindings maintained by the project and community. Early pilots will directly measure approvals per benign workflow and user tolerance for tokenized chat views before expanding scope.

### The "First Five Minutes" Experience
1. Install lightweight CLI (`uv tool install cloakkernel`, zero PyTorch/ML runtime required).
2. Run `cloak init` — wraps existing Claude Desktop / Cursor MCP configs with the `cloak serve --stdio` shim, applies curated bindings for recognized servers, runs an interactive wizard for any unbound tools, and opens explicit first-pin review of tool descriptions.
3. Ask the assistant to modify a local note or SQLite record: CloakKernel snapshots the pre-state, executes the approved mutation, and logs the verified checksum in the WAL.
4. Click **Undo** in the local Control Room (or run `cloak undo`): CloakKernel verifies the target has not been modified externally and restores the exact pre-transaction state byte-for-byte.

### Secondary Developer Capability
* **Cloaked Cassette Replay:** Because the WAL records cloaked JSON-RPC envelopes and schema digests, developers can export privacy-safe replay cassettes for deterministic regression checking and cross-model divergence testing (Strict Replay and Diff Mode) without exposing real secrets or triggering live side effects.

---

## 2. Architectural Rationale & Landscape

### Why an MCP Execution Kernel (Not a Stateless API Gateway)
Stateless API gateways (Kong, Gravitee, Bifrost) treat requests as isolated HTTP calls focused on auth headers, rate limiting, and regex DLP. Agentic MCP workflows are inherently **stateful and causally linked**: a single user intent spans 5–15 tool calls mixing untrusted external reads, sensitive local files, and non-atomic mutations. A stateless reverse proxy cannot maintain session taint across turns, cannot coordinate atomic pre-state snapshots and verified rollback across local resources, and cannot reconcile uncertain commits after transport timeouts or crashes.

CloakKernel models the local boundary as an **execution kernel daemon**: one trusted, deterministic process mediating between untrusted probabilistic reasoning (the MCP Host) and real-world state (Downstream MCP Servers).

### Rejected Architectural Alternatives
Two alternative architectures were evaluated and rejected for the core product:
1. **Upfront Formal Plan-Verification Engine (e.g., Z3/SMT plan checking + mandatory code-generation mode):** Requires replacing standard turn-by-turn MCP hosts with a custom planner and authoring formal pre/postcondition specifications for every tool. Rejected because it breaks compatibility with unmodified MCP hosts (Claude Desktop, Cursor) and creates an untenable specification burden.
2. **Distributed Multi-Agent Service Mesh (e.g., Kubernetes/Temporal-style fleet proxy):** Targets cloud-hosted multi-agent clusters rather than local-first personal and developer workspaces. Rejected for core v2 because it introduces heavy operational infrastructure, moves raw personal data off-device, and competes head-on with cloud hyperscaler gateways.

### Prior Art & Honest Positioning
Individual building blocks inside CloakKernel build on established prior art: Dynamic Information-Flow Control (DIFC) for LLM agents (CaMeL, FIDES), durable WAL/Saga execution (Temporal, Restate), local PII pseudonymization proxies (`shadow-vault`, `mcp-shield-pii`), VCR-style test cassettes, and MCP tool-description pinning / traffic analysis (e.g., Invariant Labs `mcp-scan` and gateway tooling—*subject to current-state verification in Section 11*).

CloakKernel's differentiation lies specifically in the **integrated local-first combination** for unmodified hosts: **snapshot-based verified local undo tied directly to taint- and sink-aware human approvals and local data minimization**.

| Solution Category | Representative Examples | Primary Strengths | Architectural Gap Addressed by CloakKernel |
| :--- | :--- | :--- | :--- |
| **Cloud MCP Portals & Enterprise Gateways** | AWS AgentCore Gateway, Cloudflare MCP Portals, IBM ContextForge, Gravitee, Bifrost | Enterprise IAM/OAuth federation, centralized multi-tenant routing, rate limiting | Cloud-hosted (raw local data leaves the device); no local filesystem/SQLite pre-state snapshots or transactional undo; call-isolated policies |
| **Local PII Masking Proxies** | `shadow-vault`, `mcp-shield-pii` | Drop-in local stdio PII pseudonymization | No sink/taint policy enforcement, no transactional WAL/idempotency, no rollback, no supply-chain pinning |
| **MCP Security Scanners & Flow Gateways** | Invariant Labs `mcp-scan` / gateway *(verify exact current scope — Section 11)* | Tool-description pinning, flow inspection rules | Focused on static/runtime inspection rather than transactional WAL, local pre-state snapshotting, and verified LIFO undo |
| **Durable Workflow Runtimes** | Temporal, Restate | Production-grade durable execution, retries, Saga orchestration | Requires rewriting agents inside proprietary SDKs; zero MCP transparency, no data minimization or taint tracking |
| **Academic DIFC Planners** | CaMeL, FIDES, CaMeLoT | Strong theoretical prompt-injection defenses via dual-LLM / formal plans | Requires custom planners/interpreters; incompatible with unmodified MCP hosts; no transactional rollback |
| **Process Sandboxes** | Anthropic `sandbox-runtime`, Docker MCP Toolkit | Strong OS/container confinement of rogue MCP server processes | Coarse static confinement; cannot stop semantic misuse of permitted tools (e.g., leaking a permitted file through a permitted network tool) or provide transactional undo |
| **Agent Observability** | LangSmith, Arize Phoenix | Rich tracing, latency/cost dashboards, evaluation UIs | Passive telemetry only; cannot enforce inline policy, prevent exfiltration, or roll back local mutations |

---

## 3. System Architecture & Execution Pipeline

### 3.1 Single-Daemon Topology with Thin Stdio Shim
Running an independent kernel process per MCP host invocation causes multi-writer contention on SQLite, sequence/chain forks, and Control Room port collisions. CloakKernel therefore uses a **single-daemon topology**:

* **`cloakd` (Single Long-Lived Local Daemon):** Sole owner of `vault.db`, `ledger.db`, `snapshots/`, `mcp.lock.json`, `tool_bindings.yaml`, monotonic WAL sequence numbers, and the Control Room server. Acquires an exclusive OS lock (`flock` on Unix / lockfile on Windows) at startup; refuses to start a second instance on the same data directory.
* **`cloak serve --stdio` (Thin Stdio Shim):** Configured as the command in Claude Desktop, Cursor, or CLI hosts. Auto-spawns `cloakd` if not running, connects over a **Unix domain socket** (`~/.cloak/run/cloakd.sock`, `0600` permissions; named pipe on Windows) with OS peer-credential verification, and transparently multiplexes JSON-RPC frames.
* **Session Isolation:** Each connected host shim receives a unique `session_id`. Session taint vectors, issued-handle registries, and implicit transaction windows are strictly scoped per `session_id` so multiple hosts (e.g., Claude Desktop and Cursor) can safely share one vault, ledger, and Control Room without cross-contaminating taint state.
* **Optional Local Streamable HTTP:** Supported behind configuration once target host support is empirically verified (Section 11); the stdio shim over Unix domain socket is the primary, universal transport.

### 3.2 Hexagonal Pipeline Architecture (Enforced Boundaries)
Instead of loosely coupled conceptual layers with circular calls, `cloakd` is structured as a **single-direction staged execution pipeline** backed by narrow, dependency-injected ports inside a `ports` package. Import direction is mechanically enforced in CI via `import-linter`.

#### Staged Execution Pipeline
Every tool invocation traverses a fixed sequence of stages:
1. **Validate & Verify Pin:** Verify tool identity, structural schema digest, binding digest, and protocol compliance.
2. **Idempotency & Duplicate Check:** Deduplicate in-flight transport retries (`R2`–`R4` only); flag post-commit repeats; bypass cache for `R0`.
3. **Resolve Handles & Context:** Validate every handle against the session's issued-handle registry; gather handle labels, session taint sources, target reversibility (`R0`–`R4`), sink class, and extracted egress destinations.
4. **Evaluate Policy:** Execute the pure, side-effect-free `PolicyEngine.decide(...)` function.
5. **Human Approval Gate (if required):** Persist `AWAITING_APPROVAL` bound to the **canonical hydrated payload hash**; surface hardened card in Control Room; await user decision or return structured `pending_approval`.
6. **Pre-State Snapshot & Concurrency Check (if `R2`):** Capture atomic/verified pre-state snapshot and record target checksum/version.
7. **Single Auditable Hydration & Dispatch Gate:** Flush `DISPATCHED` durably to WAL; invoke the sole `Hydrator` component (the **only** code path permitted to call `VaultPort.decrypt`) after re-verifying the hydrated payload hash; dispatch to downstream MCP server.
8. **Record Outcome & Post-State:** Compute post-state checksum (for `R2`), persist `COMMITTED` / `FAILED` / `UNCERTAIN` to WAL.
9. **Cloak, Escape & Taint Result:** Apply multimodal fail-closed filter, escape literal token strings and untrusted URLs/markdown images, pseudonymize sensitive fields, update session taint sources, and attach any pending synthetic rollback notices before returning to the host.

#### Core Internal Ports (`cloakkernel.ports`)
* `RegistryPort`: Loads pinned manifests (`mcp.lock.json`) and curated bindings (`tool_bindings.yaml`).
* `VaultPort`: Manages envelope-encrypted handle storage, session-issued handle tracking, and HMAC-SHA256 dedup lookup. `decrypt()` is restricted strictly to `Hydrator`.
* `PolicyPort`: Pure deterministic evaluator over `(handle_labels, taint_state, r_class, sink_class, destination, binding)`.
* `LedgerPort`: Append-only WAL persistence, idempotency lookup, signed checkpoints, and crash recovery.
* `SnapshotPort`: Pre-state capture, encrypted blob storage, checksum verification, and LIFO restoration.
* `DispatcherPort`: Downstream MCP process lifecycle, lazy keychain credential injection, and JSON-RPC framing.

### 3.3 High-Level System Architecture Diagram

```mermaid
flowchart LR
    User(("Human User"))
    HostA["MCP Host A\n(Claude Desktop)\n[UNTRUSTED ZONE]"]
    HostB["MCP Host B\n(Cursor / CLI)\n[UNTRUSTED ZONE]"]

    ShimA["cloak serve --stdio\n(Thin Shim)"]
    ShimB["cloak serve --stdio\n(Thin Shim)"]

    subgraph Daemon["cloakd — Single Local Deterministic Execution Kernel (TRUSTED · NO LLM)"]
        direction TB
        UDS["UDS / Named Pipe Listener\n(Session Multiplexer + Peer Cred Check)"]
        Pipe["Staged Request Pipeline\n1.Pin -> 2.Dedup -> 3.Handles -> 4.Policy -> 5.Gate -> 6.Snapshot -> 7.Hydrate/Dispatch -> 8.WAL -> 9.Cloak"]

        subgraph Ports["Isolated Ports (One-Way Imports via import-linter)"]
            direction LR
            Reg["RegistryPort\n(Bindings + Pins)"]
            Pol["PolicyPort\n(Pure Evaluator)"]
            Hyd["Hydrator Gate\n(Sole Vault.decrypt)"]
            Snap["SnapshotPort\n(CoW / AES-GCM)"]
            Disp["DispatcherPort\n(Lazy Cred Spawn)"]
        end

        Vault[("vault.db\nEnvelope AES-256-GCM\n+ OS Keychain MK")]
        Ledger[("ledger.db\nSQLite WAL + Triggers\n+ Signed Checkpoints")]
        Snaps[("snapshots/ (0700)\nReflink / Encrypted\n+ TTL Expiry")]
        CR["Out-of-Band Control Room\nFastAPI + SSE (Escaped UI)\nDe-Cloaked View + Approvals + Undo"]

        UDS --> Pipe
        Pipe --> Reg & Pol & Snap & Disp
        Pipe --> Hyd
        Hyd <--> Vault
        Pipe <--> Ledger
        Snap <--> Snaps
        CR <--> Ledger
        CR <--> Vault
    end

    subgraph Servers["Downstream MCP Servers (Pinned; OS-Confined in Prod Baseline)"]
        S1["documents (FS)\nR0 / R2 · LOCAL_CLOSED"]
        S2["finance (SQLite)\nR0 / R2 · LOCAL_CLOSED"]
        S3["inbox (Local Mail)\nR0 · UNTRUSTED Source"]
        S4["mail_sender (SMTP)\nR4 · EXTERNAL_RECIPIENT"]
    end

    User -->|"Prompt"| HostA
    User <-->|"Out-of-Band Approvals,\nClean-Context Reset, Undo"| CR
    HostA <-->|"stdio"| ShimA
    HostB <-->|"stdio"| ShimB
    ShimA <-->|"UDS (0600)"| UDS
    ShimB <-->|"UDS (0600)"| UDS
    Disp <-->|"Hydrated Args\n(Post-Policy + Snapshot)"| S1 & S2 & S3 & S4
```

### 3.4 Complete MCP Request Lifecycle

```mermaid
sequenceDiagram
    autonumber
    participant H as MCP Host (Untrusted)
    participant S as Stdio Shim
    participant P as cloakd Pipeline
    participant V as Vault & Hydrator
    participant L as WAL & Snapshotter
    participant CR as Control Room (User)
    participant DS as Downstream MCP Server

    H->>S: tools/call (req_id, tool_id, cloaked_args)
    S->>P: Forward frame (session_id, req_id)

    P->>P: Verify tool_id + structural schema & binding pin (mcp.lock.json)
    alt Structural Drift or Unapproved High-Severity Description Drift
        P-->>H: isError=true (QUARANTINED_SCHEMA_DRIFT)
    end

    P->>L: Check Dedup (R2-R4 ONLY; skip for R0)
    alt In-Flight Retry Match (session_id, req_id)
        L-->>H: Reattach to in-flight call / pending_approval handle
    else Post-Commit Identical Mutating Call (new req_id, same tx_id & args)
        L-->>H: isError=true (DUPLICATE_OF_RECEIPT + confirmation/nonce hint)
    end

    P->>V: Validate all handles exist in session issued-handle set
    alt Unissued / Forged Handle Detected
        V-->>H: isError=true (UNKNOWN_HANDLE; no existence oracle; log alert)
    end

    P->>P: PolicyPort.decide(handles, taint_sources, r_class, sink_class, egress_dest)
    alt Decision == HARD_DENY
        P->>L: Record DENIED in WAL
        P-->>H: isError=true (POLICY_BLOCKED + reason code)
    else Decision == REQUIRE_APPROVAL (R4, Tainted R2/R3, or Tainted Egress)
        P->>V: Compute canonical hydrated_payload_hash & escaped card preview
        P->>L: Write WAL state = AWAITING_APPROVAL (hydrated_payload_hash)
        P->>CR: Push Hardened Approval Card (Taint Lineage + Homoglyph/Domain Flags)
        Note over P,CR: Wait up to host-profile timeout (emit progress if supported); else return pending_approval
        alt User Denies or TTL Expires
            CR->>L: Record DENIED (optional user-triggered LIFO rollback of tx_id)
            P-->>H: isError=true (ACTION_DENIED_BY_USER)
        else User Approves
            CR->>L: Record APPROVED (approver=local_user, hydrated_payload_hash)
        end
    end

    opt Reversibility Class == R2 (Local Mutable)
        P->>L: Capture Pre-State Snapshot (FS reflink/AES-GCM or SQLite backup) + pre_checksum
    end

    P->>L: Durably flush WAL state = DISPATCHED (fsync before external side effect)
    P->>V: Hydrator re-verifies hydrated_payload_hash and decrypts handles in memory
    P->>DS: tools/call(hydrated_args)

    alt Downstream Success
        DS-->>P: Raw Result
        P->>L: Compute post_checksum (if R2) & commit WAL state = COMMITTED
        P->>V: Multimodal filter -> Escape literal tokens & untrusted URLs -> Cloak & Tag Taint
        P-->>H: Cloaked Result + receipt_id (+ any pending synthetic rollback notice)
    else Downstream Timeout or Transport Crash
        P->>L: Update WAL state = UNCERTAIN (never blind-retry R2-R4)
        P-->>H: isError=true (UNCERTAIN_OUTCOME + reconcile status)
    else Downstream Explicit Error
        DS-->>P: Error Payload
        P->>L: Update WAL state = FAILED (optional LIFO rollback if atomic tx)
        P->>V: Cloak & scrub error text (remove leaked paths/secrets)
        P-->>H: isError=true (CLOAKED_ERROR)
    end
```

---

## 4. Core Primitives & Subsystems

### 4.1 Curated Per-Tool Binding & Effect Registry (`tool_bindings.yaml`)
CloakKernel requires **zero code modifications** to downstream MCP servers, but it does **not** claim zero metadata configuration. Safe snapshotting, sink classification, R3 compensating actions, and crash reconciliation require explicit per-tool knowledge. Downstream server annotations (`readOnlyHint`, `destructiveHint`, `openWorldHint`) are self-reported by semi-trusted code and are treated strictly as **untrusted hints**: they may only make a policy decision *stricter*, never looser.

* **Binding Artifact (`tool_bindings.yaml`):** Shipped by CloakKernel for the reference Paperwork Pack and common local servers (filesystem, SQLite), and extensible by users and community PRs.
* **Fail-Closed Default:** Any tool absent from `tool_bindings.yaml` defaults to `r_class: R4`, `sink_class: OPEN_WORLD`, `content_policy: WITHHOLD_NON_TEXT`, and mandatory human approval.
* **Interactive Onboarding (`cloak init`):** Flags unbound tools on connected servers, launches an interactive binding wizard to classify them, writes the resulting entries to `tool_bindings.yaml`, and includes the binding digest inside `mcp.lock.json` so binding edits are audited and reviewable.
* **Maintenance Model:** Core maintainers curate bindings for top reference servers (filesystem, SQLite, local mail/notes); community bindings follow a versioned PR schema validated by automated binding tests.

### 4.2 Orthogonal Classification: Reversibility $\times$ Sink Class $\times$ Taint
Reversibility and data egress are orthogonal axes. A read-only HTTP `GET` to `https://attacker.test/?q=<secret>` is fully reversible (`R0`) yet still exfiltrates data. CloakKernel therefore separates **Reversibility Class** from **Sink Class** and evaluates policy over the full tuple:

$$\text{Decision} = f(\text{HandleLabels},\ \text{SessionTaint},\ \text{R-Class},\ \text{SinkClass},\ \text{EgressDestination},\ \text{Binding})$$

#### Axis 1: Reversibility Classes (`R0`–`R4`)
| Class | Definition | Snapshot / Undo Mechanism | Dedup Behavior |
| :--- | :--- | :--- | :--- |
| **`R0`** | Pure read / query (no state mutation) | None needed | **Never cached** (always executes live) |
| **`R1`** | Idempotent / ephemeral scratch state | Optional / none | In-flight retry dedup only |
| **`R2`** | Local mutable state (files, SQLite, local drafts) | Verified pre-state snapshot + checksum-checked LIFO restore | Retry dedup + post-commit duplicate notice |
| **`R3`** | Remote/local mutation with declared inverse tool | LIFO compensating tool invocation via `inverse_tool` binding | Retry dedup + post-commit duplicate notice |
| **`R4`** | Irreversible external effect (SMTP email, webhook, payment, delete) | Cannot roll back; gated by Out-of-Band Approval before dispatch | Retry dedup + post-commit duplicate notice |

#### Axis 2: Sink Classes (Data Egress Taxonomy)
| Sink Class | Definition | Examples |
| :--- | :--- | :--- |
| **`LOCAL_CLOSED`** | Strictly local state with no network egress and no external visibility | Local filesystem read/write, local SQLite query/update |
| **`LOCAL_DEVICE`** | Local OS/application side effect outside the closed workspace | Local clipboard, OS notifications, local desktop app IPC |
| **`OPEN_WORLD`** | Network-reachable tool capable of contacting arbitrary hosts or URLs (including `R0` reads!) | HTTP `fetch`, web search, remote API query |
| **`EXTERNAL_RECIPIENT`** | Sends data to a named external third party | SMTP/email send, Slack/messaging post, external webhook |

* **Argument-Level Egress Extraction:** Bindings declare `egress_fields` (JSONPath expressions pointing to URL, hostname, or recipient fields) so the policy engine extracts and validates concrete destinations against kernel-owned trusted lists and handle `allowed_sinks`.

#### Axis 3: Confidentiality $\times$ Integrity Taint Lattice
* **Confidentiality:** `PUBLIC (0)` $<$ `INTERNAL (1)` $<$ `CONFIDENTIAL (2)` (identifiers, account numbers, medical IDs, personal names, secrets).
* **Integrity:** `UNTRUSTED (0)` (external emails, third-party PDFs, web responses) $<$ `LOCAL_VERIFIED (1)` (structured local DBs, user CSVs) $<$ `TRUSTED_USER (2)` (user config, kernel-owned contacts, user gazetteer).

#### Core Deterministic Policy Matrix (Summary)
| Trigger Condition | Default Policy Outcome | Notes |
| :--- | :--- | :--- |
| Any `CONFIDENTIAL` handle $\rightarrow$ `OPEN_WORLD` (including `R0`!) | **HARD_DENY** (or explicit declassification if bound) | Closes `R0` GET/search exfiltration hole |
| `CONFIDENTIAL` handle + `UNTRUSTED` session $\rightarrow$ `EXTERNAL_RECIPIENT` (destination not in `TRUSTED_USER` contacts) | **HARD_DENY** (escalatable only via explicit Control Room Taint Declassification) | Displays full taint source lineage |
| `UNTRUSTED` session $\rightarrow$ `R2` or `R3` write (even with **zero** confidential handles) | **REQUIRE_APPROVAL** (unless target matches explicit `sandboxed_scratch` binding) | Closes integrity attacks (note overwrite, record poisoning, amount tampering) |
| Any `R4` tool (regardless of taint) | **REQUIRE_APPROVAL** | Always requires out-of-band hydrated-payload approval |
| `TRUSTED_USER` / `LOCAL_VERIFIED` session $\rightarrow$ `R0`/`R2` on `LOCAL_CLOSED` | **ALLOW** (with pre-state snapshot for `R2`) | Low-friction benign local work; remains undoable |
| Unbound / unknown tool | **REQUIRE_APPROVAL** (`R4` + `OPEN_WORLD`) | Fail-closed default |

### 4.3 Session-Bound Provenance Handles & Cloak Pipeline
CloakKernel preserves Cloakroom's deterministic local pseudonymization pipeline while addressing handle forgery, literal-token injection, multimodal leakage, and honest privacy terminology.

* **Data Minimization, Not Anonymization:** CloakKernel keeps an analytical tier (monetary amounts, dates, generic document structure) visible so cloud models can perform arithmetic and reconciliation. Because combinations of visible amounts, dates, and institutional names can permit re-identification, this mechanism is explicitly classified as **data minimization / pseudonymization**, never formal anonymization.
* **Deterministic Cloak Pipeline (Outbound to Host):**
  1. **Multimodal Fail-Closed Filter:** Non-text content (images, audio, PDFs-as-images, arbitrary binary blobs) is withheld by default unless explicitly permitted by `content_policy` in `tool_bindings.yaml`. Withheld items are replaced with a structured placeholder and a local Control Room inspection link. *(Local OCR feeding the text cloak pipeline is an optional future extension.)*
  2. **Literal-Token Escaping:** Scans raw tool outputs for strings matching CloakKernel's handle syntax (e.g., attacker-planted `[ACCT_1]` inside an email or PDF) and neutralizes them (e.g., escaping brackets or inserting a canonical escape prefix) before issuing real handles, ensuring attacker text can never spoof or probe kernel handles.
  3. **Untrusted Output-Channel Sanitization:** For outputs from `UNTRUSTED` sources, neutralizes markdown image syntax (`![...](...)`) and live external URLs to reduce risk of host-rendered markdown exfiltration.
  4. **Deterministic Detection & Pseudonymization:** Applies `ahocorasick_rs` personal gazetteer matching, checksum-validated detectors (Luhn, Verhoeff), field-level policies from `tool_bindings.yaml`, and a fail-closed leak tripwire. Replaces sensitive values with **Session-Bound Provenance Handles** (`[TYPE_N#xxx]` or session-scoped handle format—see Section 11 for empirical model usability verification).
* **Unforgeable, Session-Bound Handle Enforcement (Inbound from Host):**
  * Handles are **pseudonym handles carrying provenance metadata**, not OS cryptographic capabilities, unless paired with unforgeable session binding.
  * `VaultPort` maintains a strict `issued_handles: set[str]` per `session_id`.
  * When a host submits tool arguments containing any handle-shaped token, `cloakd` verifies the token was explicitly emitted in the current `session_id`. Unissued handles are rejected immediately with a uniform structured error (`UNKNOWN_HANDLE`, leaking zero existence oracle information). Repeated unknown-handle attempts trigger rate limiting and a security alert in the Control Room.
  * Schema rewriting strips restrictive JSON Schema validators (such as `format: email`) on rewritten tool definitions so models accept handles cleanly.

### 4.4 Policy Engine, Taint Scoping & Out-of-Band Human Gate
* **User-Only Taint Reset (No LLM Bypass):** The `tx_begin` tool creates a logical transaction boundary only and **never** alters session taint state. Taint reset ("Start clean context") is exclusively an out-of-band Control Room action authenticated to the local user and recorded in the WAL with approver identity. If a host signals a new conversation, `cloakd` may prompt the user in the Control Room to confirm a clean context, never resetting automatically on untrusted host signals.
* **Provenance-Protected Contacts Store:** Trusted recipients used to distinguish known contacts from unknown external addresses live in a **kernel-owned table** (`trusted_contacts`) inside `ledger.db` (or carry explicit `TRUSTED_USER` provenance). Downstream MCP tools cannot write to `trusted_contacts`. Any contact discovered or added via a tool call or under `UNTRUSTED` taint is ineligible for policy downgrades until explicitly promoted by the user in the Control Room.
* **Per-Source Taint Tracking & Scoped Declassification (Alert-Fatigue Control):** Rather than a single irreversible session taint bit, `cloakd` tracks individual `TaintSource` records (e.g., `inbox#12`, `doc#4`). Users can:
  * Inspect exactly which untrusted source triggered an approval.
  * Dismiss a specific benign source via the Control Room.
  * Grant **scoped, expiring declassification cards** (scoped to a single action, a specific destination, or a specific source, with a configurable TTL).
  * Approve batched `R2` writes from a single tainted workflow in one Control Room confirmation when desired.
* **Hardened Out-of-Band Approval Cards:**
  * All attacker-controlled strings (email bodies, filenames, arguments) are rendered strictly as **escaped plain text** (never HTML or Markdown).
  * Destinations and email addresses are checked for **homoglyphs and punycode** and flagged prominently whenever outside `trusted_contacts`.
  * The approval challenge is bound to `SHA-256(canonical_json(hydrated_args))` — the **exact real values** that will be transmitted downstream, not the cloaked placeholders. `Hydrator` recomputes and verifies this digest immediately before dispatch to prevent approve-one-thing-execute-another mismatches.

### 4.5 Transactional WAL, Idempotency, Snapshots & Verified Rollback
* **Scoped Idempotency & Duplicate Handling:**
  * Applies **strictly to mutating classes (`R2`, `R3`, `R4`)**. `R0` reads are never deduplicated or served from WAL cache (preventing stale reads after writes).
  * **In-Flight Transport Retry Deduplication:** Keyed by `(session_id, jsonrpc_request_id)` within a short active window. Reattaches retries of an in-flight or `AWAITING_APPROVAL` call without creating duplicate approvals or side effects.
  * **Post-Commit Semantic Duplicate Guard:** Keyed by $H(\text{tx\_id}, \text{tool\_id}, \text{canonical\_args})$. If a *new* JSON-RPC request repeats an already-`COMMITTED` mutating call within the same transaction, `cloakd` does **not** silently suppress it (which would break intentional repeats like logging two identical expenses); instead, it returns a structured `DUPLICATE_OF_RECEIPT` notice referencing the prior receipt and accepts an explicit confirmation or caller-supplied `idempotency_nonce` to proceed.
  * **Transaction Boundaries:** Explicit transactions use `tx_begin` / `tx_undo`. Because MCP has no protocol-native turn boundary, implicit transactions are explicitly defined as a **configurable time-window heuristic plus user-confirmed Control Room boundaries**.
* **Encrypted, Expiring Pre-State Snapshots (`R2`):**
  * Stored under `~/.cloak/snapshots/` with strict `0700` directory permissions.
  * **Filesystem (`snapshot_kind: fs`):** Uses copy-on-write reflinks (`clonefile` on APFS / `FICLONE` on Linux) for sub-millisecond capture on user-owned files—explicitly noting that CoW clones inherit the underlying local filesystem's encryption/exposure posture—and encrypts fallback copy snapshots and any snapshots retained beyond the active transaction window using **AES-256-GCM** with a key derived from the master key. Enforces configurable per-file size caps (default 50 MB), TTL expiry, and secure deletion on expiry or transaction finalization.
  * **SQLite (`snapshot_kind: sqlite`):** Uses SQLite's online backup API (or `VACUUM INTO`) coordinated with the downstream server where supported; otherwise requires `tool_bindings.yaml` to declare `quiescence_model: between_calls` (verified empirically per reference server in Section 11) rather than blindly copying a live WAL-mode database file.
* **Verifiably Correct LIFO Rollback:**
  1. Before restoring any `R2` target, `SnapshotPort` computes the target's `current_checksum` (SHA-256) and verifies `current_checksum == entry.post_checksum`.
  2. If `current_checksum != entry.post_checksum` (indicating an external human edit or concurrent writer modified the file after the agent wrote it), rollback **aborts cleanly** with `CONFLICT_STALE_STATE` and presents a **three-way diff** (`pre_snapshot` vs. `post_state` vs. `current_state`) in the Control Room—never silently clobbering concurrent edits.
  3. On checksum match, `cloakd` restores targets in strict LIFO order, executes declared `R3` `inverse_tool` compensators, verifies post-restore SHA-256 matches `pre_checksum`, and appends a `COMPENSATED` WAL entry.
  4. **LLM Context Synchronization:** Because rolling back local disk state does not erase the host LLM's conversation history, `cloakd` injects a **synthetic rollback status notice** into the next tool response for that `session_id` (and surfaces it via `inspect_status`), explicitly informing the model which files/records were reverted so it does not act on stale memory.
* **Deterministic Crash Recovery (`cloakd` Startup):**
  * Scans `ledger.db` on startup for unfinished transitions:
    * Any entry in `DISPATCHED` transitions to `UNCERTAIN` (never auto-retried for `R2`–`R4`).
    * Any stale `AWAITING_APPROVAL` past TTL expires to `DENIED`.
  * For `UNCERTAIN` entries, executes the tool binding's `reconcile_probe` if declared; otherwise surfaces an unresolved-commit alert in the Control Room for manual user verification.
* **Append-Only Ledger Integrity & Signed Checkpoints:**
  * `wal_entries` is enforced append-only via SQLite triggers rejecting `UPDATE` and `DELETE` on finalized fields.
  * Each entry hash is chained and signed using a **dedicated Ledger Signing Key** stored in the OS Keychain (separate from the Vault Master Key), verified on startup and via `cloak verify`.
  * **External Anchoring (Production Baseline):** Periodic signed checkpoints can be exported to an external anchor (user-selected backup path, append-only git repository, or remote transparency log). *Honest limit:* Without an external anchor, local-only hash chaining detects accidental corruption and unprivileged tampering, not a same-UID attacker who controls both disk and keychain.

### 4.6 Supply-Chain Pinning (`mcp.lock.json`)
Real MCP servers frequently embed dynamic context (e.g., current table names or directory listings) inside tool descriptions. Naive whole-payload hash-and-quarantine produces constant false positives. CloakKernel splits pinning into two tiers:

* **Tier 1 — Strict Structural Pinning:** Computes `structural_hash = SHA-256(canonical(tool_name, input_schema, tool_binding_digest))`. Any structural mutation immediately quarantines the tool until explicitly re-approved.
* **Tier 2 — Semantic Description Diffing:** Computes `description_hash` separately. Supports `dynamic_description_patterns` in `tool_bindings.yaml` for known benign variable regions. When a description changes outside declared dynamic regions, a deterministic semantic diff classifier flags **high-severity mutations** (added imperative instructions, URLs, references to secrets/exfiltration, or drastic token expansion) for quarantine, while surfacing **low-severity benign edits** for lightweight review.
* **No Silent TOFU:** On initial server onboarding (`cloak init`), `cloakd` displays the full tool schemas and descriptions for explicit user confirmation (with optional comparison against a published upstream server digest) before writing `mcp.lock.json`.
* **Control Room Re-Approval Workflow:** Shows side-by-side red/green schema and description diffs with **Accept & Update Pin**, **Reject**, or **Quarantine Server** actions; every decision is persisted to the WAL.
* **Known Limit:** Manifest pinning catches metadata/description rug pulls, not silent backend code mutations that preserve identical schemas—making downstream OS confinement (Section 7.3) the complementary production defense.

### 4.7 Secondary Developer Feature: Cloaked Cassette Replay
Exporting cloaked `wal_entries` produces a portable, PII-minimized replay cassette containing tool schemas, cloaked arguments, and cloaked responses. CloakKernel defines two explicit replay modes:

1. **Strict Replay Mode:** Re-serves recorded responses for identical call sequences against a virtual MCP server. Deterministically halts and reports the exact `first_divergence_index` and argument diff if the replayed run diverges.
2. **Diff Mode (Cross-Model Regression):** Runs an alternative LLM against the virtual cassette server. When the candidate model invokes a tool call absent from the cassette, the virtual server returns a structured `NO_RECORDED_RESPONSE` error and logs the divergence. Output is a structured regression report detailing **first-divergence index**, **unseen-call rate**, **policy-violation delta**, and **measured wall-clock runtime** (no unverified fixed-time claims).

---

## 5. Core Data Models & Execution State Machine

### 5.1 Core Typed Schemas

#### A. Per-Tool Binding (`tool_bindings.yaml`)
```python
class ReversibilityClass(Enum):
    R0 = "R0"  # Pure read (never cached)
    R1 = "R1"  # Ephemeral / idempotent scratch
    R2 = "R2"  # Local mutable (snapshot + checksum rollback)
    R3 = "R3"  # Compensable via declared inverse tool
    R4 = "R4"  # Irreversible external effect


class SinkClass(Enum):
    LOCAL_CLOSED = "LOCAL_CLOSED"
    LOCAL_DEVICE = "LOCAL_DEVICE"
    OPEN_WORLD = "OPEN_WORLD"
    EXTERNAL_RECIPIENT = "EXTERNAL_RECIPIENT"


@dataclass(frozen=True)
class ToolBinding:
    server_id: str
    tool_name: str
    r_class: ReversibilityClass = ReversibilityClass.R4
    sink_class: SinkClass = SinkClass.OPEN_WORLD
    egress_fields: tuple[str, ...] = ()  # JSONPaths to URL / host / recipient args
    snapshot_kind: Literal["none", "fs", "sqlite"] = "none"
    snapshot_target: str | None = None  # JSONPath to target path / DB argument
    quiescence_model: Literal["coordinated", "between_calls", "unsafe"] = "unsafe"
    sandboxed_scratch: bool = False  # Optional auto-allow for untrusted R2 scratch
    inverse_tool: str | None = None  # For R3 compensation
    inverse_arg_map: dict[str, str] = field(default_factory=dict)
    reconcile_probe: str | None = None  # Read-after-write probe for UNCERTAIN recovery
    content_policy: Literal["withhold_non_text", "allow_media"] = "withhold_non_text"
    dynamic_description_patterns: tuple[str, ...] = ()
```

#### B. Session-Bound Provenance Handle (`vault_handles`)
```python
class Confidentiality(IntEnum):
    PUBLIC = 0
    INTERNAL = 1
    CONFIDENTIAL = 2


class Integrity(IntEnum):
    UNTRUSTED = 0
    LOCAL_VERIFIED = 1
    TRUSTED_USER = 2


@dataclass
class SessionHandle:
    handle_token: str  # e.g., "[ACCT_1#k3f]" (format finalized post-Section 11 test)
    session_id: str  # Bound strictly to issuing host session
    entity_type: str  # PERSON, ACCT, EMAIL, GOVID, MED_ID, SECRET
    keyed_hash: bytes  # HMAC-SHA256(vault_dek, canonical_value)
    ciphertext_blob: bytes  # AES-256-GCM encrypted real value
    confidentiality: Confidentiality
    integrity: Integrity
    origin_entry_id: str  # WAL entry that introduced this handle
    allowed_sinks: set[SinkClass]  # Populated from SinkClass taxonomy
    created_at: datetime
```

#### C. Per-Source Session Taint State (`TaintState`)
```python
@dataclass
class TaintSource:
    source_id: str  # e.g., "inbox#12" or WAL entry_id
    tool_id: str
    integrity: Integrity
    introduced_at: datetime
    dismissed_by_user: bool = False


@dataclass
class DeclassificationGrant:
    grant_id: str
    scope: Literal["single_action", "destination", "source"]
    target_value: str  # entry_id, destination address, or source_id
    expires_at: datetime
    approved_by: str  # Local user identity (Control Room)
```

#### D. Append-Only WAL Entry (`wal_entries`)
```python
@dataclass
class WalEntry:
    seq_no: int  # Monotonic sequence owned solely by cloakd
    entry_id: str  # UUIDv7
    session_id: str
    tx_id: str  # Explicit or heuristic window transaction ID
    jsonrpc_req_id: str  # Transport request ID for in-flight retry dedup
    traceparent: str  # W3C Trace Context header
    semantic_dedup_key: str | None  # H(tx_id || tool_id || canonical_args) for R2-R4 only
    tool_id: str
    structural_schema_hash: str  # DriftWatch Tier-1 digest
    binding_hash: str  # Digest of active ToolBinding
    reversibility_class: str  # R0 | R1 | R2 | R3 | R4
    sink_class: str  # LOCAL_CLOSED | LOCAL_DEVICE | OPEN_WORLD | EXTERNAL_RECIPIENT
    taint_sources_in: list[str]  # Active untrusted source_ids entering call
    taint_sources_out: list[str]  # Active untrusted source_ids exiting call
    cloaked_args_json: str  # Safe for replay cassette export
    cloaked_result_json: str | None  # Safe for replay cassette export
    hydrated_payload_hash: str | None  # SHA-256 of canonical hydrated args (approval-bound)
    pre_snapshot_ref: str | None  # Reflink or encrypted blob path for R2 rollback
    pre_checksum: str | None  # SHA-256 of target before mutation
    post_checksum: str | None  # SHA-256 of target after mutation (verified before undo!)
    status: str  # AWAITING_APPROVAL | DISPATCHED | COMMITTED | UNCERTAIN | FAILED | COMPENSATED | COMPENSATION_CONFLICT | DENIED
    prev_hash: str  # SHA-256 of previous WalEntry
    entry_hash: str  # SHA-256(prev_hash || canonical_fields)
    entry_signature: bytes  # Ed25519/HMAC signature via dedicated Ledger Signing Key
```

### 5.2 Call & Transaction Execution State Machine

```mermaid
stateDiagram-v2
    [*] --> VALIDATING: tools/call received
    VALIDATING --> QUARANTINED: Structural or High-Severity Description Drift
    VALIDATING --> REATTACH_INFLIGHT: In-Flight Retry Match (session_id, req_id)
    VALIDATING --> DUPLICATE_NOTICE: Post-Commit Repeat (R2-R4, new req_id, no nonce)
    VALIDATING --> POLICY_CHECK: Valid (or R0 Read)

    POLICY_CHECK --> DENIED: Hard Policy Block or Forged/Unissued Handle
    POLICY_CHECK --> AWAITING_APPROVAL: R4, Untrusted R2/R3 Write, or Tainted Egress
    POLICY_CHECK --> SNAPSHOTTING: Allowed (R2)
    POLICY_CHECK --> DISPATCHED: Allowed (R0 / R1 / R3) & WAL Flushed

    AWAITING_APPROVAL --> DENIED: User Denies, TTL Expires, or Startup Crash Expiry
    AWAITING_APPROVAL --> SNAPSHOTTING: User Approves (Hydrated Hash Verified) & R2
    AWAITING_APPROVAL --> DISPATCHED: User Approves (Hydrated Hash Verified) & Non-R2

    SNAPSHOTTING --> DISPATCHED: Snapshot + Pre-Checksum Recorded & WAL Flushed

    DISPATCHED --> COMMITTED: Downstream OK + Post-Checksum Recorded
    DISPATCHED --> FAILED: Explicit Downstream Error
    DISPATCHED --> UNCERTAIN: Transport Timeout, Server Crash, or cloakd Crash Recovery

    UNCERTAIN --> COMMITTED: Reconcile Probe or User Confirms Applied
    UNCERTAIN --> FAILED: Reconcile Probe or User Confirms Not Applied

    COMMITTED --> VERIFYING_UNDO: tx_undo() or Atomic Tx Rollback
    VERIFYING_UNDO --> COMPENSATION_CONFLICT: current_checksum != post_checksum (3-Way Diff)
    VERIFYING_UNDO --> COMPENSATED: Checksum Match -> LIFO Restore OK + Context Notice
    VERIFYING_UNDO --> COMPENSATION_FAILED: Restore / R3 Inverse Error (Manual Recovery)
```

---

## 6. MCP Protocol Integration & Host Compatibility

### 6.1 Protocol Surface Coverage Matrix (Fail-Closed)
Every MCP protocol capability is explicitly classified. Anything outside the supported set is rejected fail-closed so downstream servers cannot establish covert bypasses around the cloak or policy engine.

| MCP Protocol Feature | Handling Status | Security & Cloak Behavior |
| :--- | :--- | :--- |
| **`tools/list` & `tools/call`** | **Proxied + Cloaked + Gated** | Structural/semantic pinning, binding lookup, handle validation, policy/taint gate, WAL, snapshot, cloak |
| **`tools/list_changed`** | **Intercepted & Re-Verified** | Triggers immediate catalog re-index and DriftWatch pin verification before exposing updates to host |
| **`resources/list` & `resources/read`** | **Proxied + Cloaked + Tainted** | Routed through multimodal filter, literal-token escaping, cloak pipeline, and taint source tagger; also exposes read-only kernel resources (`cloak://tx/{id}/diff`) |
| **`prompts/list` & `prompts/get`** | **Proxied + Pin-Checked (or Blocked)** | Prompt templates pinned like tool descriptions; untrusted prompt arguments cloaked/tainted; configurable block-by-default |
| **`sampling/createMessage`** *(server-initiated)* | **Blocked by Default (Optional Gated Proxy)** | **Critical bypass closure:** Downstream servers calling `sampling` would reach the cloud LLM directly. Rejected by default; optional mode routes through Cloak + Policy + User Approval |
| **`elicitation/create`** *(server-initiated)* | **Blocked by Default (Optional Control Room Route)** | Rejected by default; optional mode routes user prompts strictly through the Control Room rather than untrusted host chat |
| **`notifications/progress` & `notifications/cancelled`** | **Passed Through (Sanitized)** | Forwarded cleanly so long-running tools and approval waits work reliably; progress messages stripped of leaked tokens |
| **`resources/subscribe` & `subscriptions/listen`** | **Optional (Capability-Negotiated)** | Disabled unless explicitly enabled and verified on target host; payload updates pass through cloak pipeline |
| **Long-Running Tasks / `input_required`** | **Optional (Capability-Negotiated)** | Never assumed; falls back to primary `pending_approval` + `inspect_status` flow |

### 6.2 Dual Tool Exposure Modes
Large tool catalogs benefit from meta-tool discovery, while small curated workspaces perform better when models see native schemas and host-native tool UIs. CloakKernel supports both modes routed through the exact same internal execution pipeline:

1. **Native Passthrough Mode (Recommended Default for Small Catalogs, $\le 20$ tools):** Exposes pinned downstream tools directly to the host with rewritten JSON Schema constraints (e.g., removing `format: email` so handles pass validation), plus two lightweight kernel control tools (`tx_undo`, `inspect_status`). Maximizes LLM tool-calling accuracy and preserves host UI ergonomics.
2. **Meta-Tool Façade Mode (Optional for Large Catalogs, $> 20$ tools):** Exposes `discover_tools`, `invoke_tool`, `inspect_status`, `tx_begin`, and `tx_undo`, backed by lightweight BM25 discovery (zero-torch default) to compress prompt tool-catalog tokens.

Both modes are benchmarked side-by-side on task completion and token overhead (Section 10).

### 6.3 Approval Continuation & Host Timing
* **Primary Tested Path:** Out-of-band Control Room approval paired with `pending_approval` return status and `inspect_status` polling.
* **Configurable Per-Host Wait Profiles:** Rather than hardcoding a single wait timeout (e.g., 25 s), `cloakd` maintains configurable per-host timeout profiles (empirically verified per target host in Section 11) and emits MCP `notifications/progress` heartbeats during approval waits where the host supports them.
* **Spec-Dependent Extensions:** Emerging MCP features (e.g., native `input_required`) sit strictly behind capability negotiation and are treated as optional enhancements.

### 6.4 User Visibility & De-Cloaked Control Room View
Because CloakKernel cannot rewrite rendered assistant prose inside an unmodified third-party MCP host, **the host chat transcript will display pseudonym handles** (e.g., *"Discrepancy of Rs 3,500 found for `[PERSON_1#k3f]`"*). CloakKernel addresses this honestly and practically:
* **Documentation Precision:** All documentation states explicitly that unmodified-host transparency applies to the MCP tool boundary, while raw chat prose displays handles.
* **Control Room De-Cloaked View:** The local Control Room renders a live, locally de-cloaked view of observed MCP tool interactions, approval payloads, and diffs—showing real names and account numbers exclusively on the user's screen without ever sending them back to the cloud LLM.
* **Optional Future Enhancement:** A local menu-bar / browser overlay helper for hover-resolving handles in host UIs remains an optional post-MVP extension.

---

## 7. Storage, Key Lifecycle & Security Architecture

### 7.1 Local Storage Layout (`~/.cloak/`, permissions `0700`)
* `run/cloakd.sock` (`0600`): Primary Unix domain socket for stdio shims and Control Room IPC.
* `vault.db` (`0600`): SQLite database storing envelope-encrypted `vault_handles` and DEK metadata.
* `ledger.db` (`0600`): SQLite database (`PRAGMA journal_mode=WAL; PRAGMA synchronous=FULL;`) containing `wal_entries` (append-only triggers), `transactions`, `approvals`, `trusted_contacts`, and signed checkpoint records.
* `snapshots/` (`0700`): Pre-state snapshot store (APFS/reflink clones or AES-256-GCM encrypted copies) governed by size caps and TTL expiry.
* `mcp.lock.json`: Cryptographically pinned structural schemas, description digests, and binding digests.
* `tool_bindings.yaml`: Curated and user-approved per-tool `R`-class, sink-class, snapshot, and content-policy bindings.

### 7.2 Cryptography, Envelope Encryption & Credential Minimization
* **Envelope Encryption for Vault:** A 256-bit **Vault Master Key (MK)** stored exclusively in the OS Keychain (macOS Keychain / Linux Secret Service / Windows Credential Manager, with per-item binary ACLs where supported) wraps per-vault **Data Encryption Keys (DEKs)**.
* **Key Lifecycle Commands:**
  * `cloak key rotate`: Generates a new MK/DEK wrapper and re-wraps DEKs without re-encrypting every historical row.
  * `cloak key export`: Produces a user-passphrase-encrypted (Argon2id + AES-256-GCM) recovery backup.
  * `cloak vault purge --older-than <duration>`: Cryptographically erases expired handles and compacts `vault.db`.
  * **Fail-Closed Missing Key:** If the OS Keychain entry is missing or inaccessible, `cloakd` **refuses to start** and never silently generates a replacement key that would orphan existing tokens.
* **Separate Ledger Signing Key:** Stored under a distinct OS Keychain item from the Vault MK so ledger verification (`cloak verify`) never requires vault decryption material.
* **Minimized Credential Concentration:** Downstream MCP server credentials (e.g., SMTP passwords, API tokens) remain stored under separate per-server OS Keychain entries, are fetched lazily by `DispatcherPort` only when spawning that specific child process, are passed strictly to that child, are never logged, and are scrubbed from downstream error payloads by the cloak pipeline.

### 7.3 Threat Model & Trust Boundaries

#### Trust Zones
* **Zone 1 (Untrusted):** Cloud LLM provider, network transit, MCP Host chat context, and external content ingested via tools (emails, web pages, third-party PDFs). Assumed arbitrarily prompt-injectable.
* **Zone 2 (Trusted Kernel):** `cloakd` process (100% deterministic code, zero LLM calls), OS Keychain, encrypted `vault.db`, `ledger.db`, and `snapshots/`.
* **Zone 3 (Human Trusted Channel):** Out-of-band Control Room UI. Core hardening removes bearer tokens from environment variables and CLI arguments (delivering credentials via one-time URL fragment or an owner-restricted socket/file) and uses strict `Origin`/CSRF checks; Unix domain socket with OS peer-credential checks is preferred for local control IPC where practical.
* **Zone 4 (Semi-Trusted Downstream Servers):** Pinned via `mcp.lock.json`. Treated as untrusted for self-reported annotations and subject to rug-pull or compromise risks.

#### Same-UID Isolation Honesty & Production Confinement Baseline
* **Honest MVP Limitation:** On a desktop OS without process confinement, any co-installed unconfined shell or arbitrary filesystem MCP server running under the **same OS user UID** can read `~/.cloak/`, inspect local loopback services, or access user-accessible keychain entries. **If an unconfined shell/filesystem server is co-installed under the same UID without OS sandboxing, the kernel trust boundary does not hold.**
* **Production Baseline Requirement:** For production deployments, `DispatcherPort` spawns downstream local MCP servers inside OS confinement (`sandbox-exec` SBPL profiles on macOS / `bubblewrap` namespaces on Linux) with explicit deny rules blocking `~/.cloak/`, Control Room sockets/ports, and OS Keychain IPC, while granting least-privilege read/write access strictly to configured workspace paths.
* **Hackathon MVP Scope:** OS confinement is deferred from the hackathon critical path (Section 9) to keep MVP delivery rock-solid; hackathon documentation and demos narrow security claims accordingly to exclude co-installed arbitrary-shell threat models.

#### Out-of-Scope Threat Channels
* **LLM Chat Output-Channel Exfiltration:** An injected LLM can emit clickable links or markdown images in host chat text containing non-cloaked context (e.g., visible amounts or encoded prose). Because `cloakd` sits on the MCP boundary and never intercepts host chat rendering, **host-rendered output-channel exfiltration is explicitly out of scope** for kernel guarantees. Partial mitigations include neutralizing URLs and markdown image syntax inside untrusted tool outputs and documenting host settings to disable remote image rendering.
* **Covert Side Channels & Silent Backend Code Mutations:** Timing/length side channels across LLM turns and silent backend code changes that keep tool schemas identical (without OS confinement enabled) remain outside manifest-pinning guarantees.

#### Supply-Chain Hygiene (Production Trust Story)
To establish user trust in a local security runtime:
* Hash-pinned dependencies (`uv.lock` with SHA-256 hashes), signed release artifacts, automated SBOM generation (CycloneDX/SPDX), and reproducible build scripts.
* Keep `PolicyPort` compact ($\sim$300–400 lines of pure typed Python with 100% branch test coverage) to enable straightforward external security audit.

### 7.4 Explicit Guarantees & Preconditions Matrix

| Capability | What CloakKernel Actually Guarantees | Required Preconditions & Explicit Limits |
| :--- | :--- | :--- |
| **Local Rollback (`R2`)** | Exact byte-for-byte restoration verified by `current == post` pre-check and `restored == pre` post-check. | Applies only to local files/SQLite covered by a `ToolBinding` with valid `quiescence_model` or coordinated backup. Aborts cleanly with 3-way diff if externally modified. Cannot undo `R4` external sends. |
| **Retry Deduplication** | At-most-once dispatch for in-flight transport retries matching `(session_id, req_id)` on `R2`–`R4`. | Never caches `R0` reads. If a remote server commits and crashes before responding, `cloakd` marks `UNCERTAIN` and refuses blind retry (uses `reconcile_probe` or escalates to user). |
| **Gated Information-Flow Policy** | Deterministic policy enforcement on gated MCP tool flows: prevents silent `CONFIDENTIAL` egress to `OPEN_WORLD` (including `R0`) and gates `UNTRUSTED`-influenced `R2`–`R4` writes/egress behind user approval. | Requires accurate `tool_bindings.yaml` (unbound tools fail closed). Does not prevent misleading LLM prose, output-channel markdown links, or same-UID bypasses if an unconfined shell server is co-installed. |
| **Local Data Minimization** | Structured/gazetteer identifiers and bound sensitive fields are replaced with session-bound handles before leaving the device; multimodal blobs fail closed by default. | Pseudonymization, not formal anonymization: visible amounts, dates, and unredacted free-text context may allow re-identification. Novel unstructured names outside the gazetteer depend on optional NER recall. |
| **Supply-Chain Pinning** | 100% detection of structural schema mutations and high-severity description drift prior to tool invocation. | Requires explicit user review at initial pin. Does not detect backend server code changes that preserve identical schemas/descriptions (mitigated in production by OS confinement). |

---

## 8. Technology Stack, Performance & Deployment

### 8.1 Modular Monolith Stack (Zero-Torch Default)
CloakKernel is implemented as a single, cleanly modularized Python daemon with strict internal port boundaries—avoiding premature microservice overhead and heavy ML runtime installs.

| Component | Choice | Rationale |
| :--- | :--- | :--- |
| **Daemon & Shim Language** | **Python 3.12 (`asyncio`)** | Official `mcp` Python SDK, rapid iteration, Rust-backed hot-path extensions (`ahocorasick_rs`), clean `import-linter` boundary enforcement. |
| **Storage (`vault.db`, `ledger.db`)** | **SQLite 3 (WAL mode, `synchronous=FULL`)** | Zero-ops embedded ACID transactions owned exclusively by `cloakd`; `BEGIN IMMEDIATE` serializes sequence numbers and dedup atomically. |
| **Cryptography** | **`cryptography` (AES-256-GCM, Ed25519, HMAC-SHA256, Argon2id) + `keyring`** | Audited cryptographic primitives with native OS Keychain integration. |
| **Policy Evaluator** | **Pure Typed Python Lattice & Sink Engine** | Compact, zero-IPC, auditable, sub-millisecond evaluator; policy definitions stored in versioned YAML/TOML (exportable to Cedar/OPA in future team control plane). |
| **Cloak & Discovery** | **`ahocorasick_rs` + Checksum Validators (Luhn/Verhoeff) + `rank-bm25`** | **Zero `torch` dependency in default install**—eliminates hundreds of MB of bloat and multi-second cold starts that trigger host `initialize` timeouts. Optional semantic embeddings (ONNX Runtime MiniLM) are an opt-in extra loaded lazily *after* `initialize` completes. |
| **Control Room UI** | **FastAPI + Uvicorn + SSE + Escaped HTMX/Lightweight Frontend** | Served from `cloakd` with zero external runtime; strict plain-text escaping on all tool/untrusted strings; real-time streaming of Approvals, Taint Lineage, WAL Undo Timeline, and De-Cloaked View. |
| **OS Confinement (Production Baseline)** | **macOS `sandbox-exec` (SBPL) / Linux `bubblewrap`** | Millisecond process spawn time vs. Docker VM overhead; confines downstream local MCP servers away from `~/.cloak/` and keychain. |

### 8.2 Durability & Latency Engineering
Because true durability on macOS (`PRAGMA fullfsync=ON`) and multi-step WAL writes (`AWAITING_APPROVAL` $\rightarrow$ `DISPATCHED` $\rightarrow$ `COMMITTED`) plus snapshotting and SHA-256 hashing incur real disk I/O, CloakKernel makes **no unmeasured latency claims** (such as "3–12 ms p50").

* **Write-Path Optimization:** Collapse unnecessary intermediate SQLite commits into grouped transactions where crash semantics allow, while strictly preserving the mandatory durable `fsync` of `DISPATCHED` **before** dispatching any `R2`–`R4` call downstream.
* **Mandatory Benchmark Profile:** Measure and report $p_{50}$, $p_{95}$, and $p_{99}$ latencies separately by class (`R0`, `R2` with reflink vs. encrypted copy, `R4`) with `synchronous=FULL` and macOS `fullfsync` both ON and OFF (Section 10 & Section 11).

### 8.3 Deployment & Scaling Trajectory
* **Local Single-User Deployment (Current Focus):** `uv tool install cloakkernel` + `cloak init`. Single local `cloakd` daemon shared across Claude Desktop, Cursor, and terminal agents over Unix domain sockets. Zero Docker, zero external DBs.
* **Future Enterprise Control Plane (Post-MVP):** Keep data minimization (`vault.db`), `Hydrator`, and local snapshots strictly at the edge/sidecar so raw secrets never traverse central networks. Sync signed `mcp.lock.json` registries, curated `tool_bindings.yaml` bundles, policy rules, and **cloaked** `WalEntry` audit streams asynchronously to a central PostgreSQL + ClickHouse Control Plane.

---

## 9. MVP Scope, Delivery Phases & Demonstration Plan

### 9.1 Reconciled Scope Matrix (Strict 5 Core Components + 1 Test Harness)
To prevent feature sprawl, the Core MVP is strictly locked to **5 tightly integrated components** plus **1 local Reference Paperwork Pack** for testing and demonstration.

| # | Component | Tier | Concrete Scope | Explicitly Deferred / Excluded from Core MVP |
| :---: | :--- | :--- | :--- | :--- |
| **1** | **Daemon, Shim & Binding Registry (`cloakd` + `tool_bindings.yaml`)** | **Core MVP** | Single-daemon `flock` ownership, `cloak serve --stdio` UDS shim, `session_id` isolation, Native Passthrough + Meta-Tool modes, curated `tool_bindings.yaml` with `R0`–`R4` + Sink Classes + `cloak init` wizard | Multi-host remote Streamable HTTP federation, enterprise central registry sync |
| **2** | **Session-Bound Cloak & Provenance Engine** | **Core MVP** | `ahocorasick_rs` gazetteer, Verhoeff/Luhn checksums, envelope-encrypted `vault.db` + OS Keychain, issued-handle validation, literal-token escaping, multimodal fail-closed filter, untrusted URL/markdown sanitization | Local OCR for scanned images, optional Presidio/NER models, screen-hover browser extension |
| **3** | **Taint, Sink & Policy Engine** | **Core MVP** | Pure `PolicyPort` over `(Handles x Taint x R-Class x SinkClass x Destination)`, integrity rules gating `UNTRUSTED` `R2`/`R3` writes, user-only taint reset, kernel-owned `trusted_contacts`, scoped expiring declassification grants | Automated dual-LLM extraction, Cedar/OPA external sidecar |
| **4** | **Transactional WAL, Snapshots & Verified Undo** | **Core MVP** | Append-only `ledger.db` (triggers + ledger signing key), mutating-only retry dedup + `DUPLICATE_OF_RECEIPT` notice, `0700` reflink/AES-GCM snapshots w/ TTL, `current == post` checksum check + 3-way conflict diff, LIFO rollback + synthetic context notice, crash recovery (`DISPATCHED -> UNCERTAIN`) | Arbitrary remote SaaS inverse synthesis, distributed locks across machines |
| **5** | **Hardened Control Room UI** | **Core MVP** | 4 focused views: (a) Hardened Approval Card (escaped text, homoglyph/domain flags, hydrated hash, taint lineage), (b) WAL Timeline with 1-Click Verified Undo & Checksum Proof, (c) De-Cloaked Local View, (d) Clean-Context Reset & Pin Re-Approval Diff | Multi-user RBAC, enterprise SSO admin portal |
| **H** | **Reference Paperwork Pack** | **Test & Demo Harness** | Local `documents` (FS), `finance` (SQLite), `inbox` (local mail), `mail_sender` (local Mailpit/SMTP) with curated `tool_bindings.yaml` and independently authored injection fixtures | Live third-party Gmail/bank OAuth integrations (avoids demo network flakiness) |
| — | **DriftWatch Dynamic Pinning** | **Core-Lite / Fast Follow** | Structural schema + binding hash pinning in `mcp.lock.json`, semantic description diffing, explicit first-pin review | Upstream transparency-log digest federation |
| — | **Cloaked Cassette Replay (`cloak replay`)** | **Advanced MVP** | Strict Replay + Diff Mode (`NO_RECORDED_RESPONSE`, divergence index, unseen-call rate) | Remote OTLP/Jaeger export |
| — | **Downstream OS Confinement & External Anchoring** | **Production Baseline** | `sandbox-exec` / `bubblewrap` profiles blocking `~/.cloak` & keychain; external checkpoint anchoring; signed releases + SBOM | eBPF runtime socket profiling |

### 9.2 Phased Implementation Roadmap
* **Phase 0 — Specification & Scope Lock:** Align README, threat model, claims precision (no overclaims), and strict 5-component MVP boundaries.
* **Phase 1 — Core Correctness & Security Guarantees:** Implement orthogonal Sink + `R0`–`R4` policy engine, `tool_bindings.yaml` registry, `UNTRUSTED` write integrity rules, user-only taint reset, mutating-only dedup + duplicate notice, and checksum-preconditioned rollback + LLM context notice.
* **Phase 2 — Hardening & Protocol Closure:** Implement single-daemon `cloakd` + stdio shim, session-bound handle validation, literal-token escaping, multimodal fail-closed filter, encrypted/expiring snapshots, provenance-protected `trusted_contacts`, MCP protocol coverage (`sampling`/`elicitation` blocked), dynamic-safe pinning, Control Room de-cloaked view, crash recovery, scoped declassification, Strict/Diff Replay, and public benchmark evaluation.
* **Phase 3 — Ergonomics & Performance Validation:** Enforce `import-linter` ports, implement envelope encryption + key CLI (`rotate`/`export`/`purge`), hardened approval cards, per-host timeout profiles, zero-`torch` BM25 default, Native Passthrough mode, and measured `fullfsync` latency benchmarks.
* **Production Baseline (Post-Hackathon):** Mandatory downstream OS confinement (`sandbox-exec`/`bubblewrap`), external signed checkpoint anchoring, signed reproducible releases + SBOM, and team control-plane sync.

### 9.3 Focused Live Demonstration Plan (One Coherent Story)
To ensure maximum clarity and credibility, the live demo tells **one unforgettable story** centered on the headline value proposition—**undoable, approval-gated agent writes protected by taint- and sink-aware policy**—rather than cramming four unrelated features into five minutes.

* **Credibility Rules:**
  * Use an **externally sourced or independently authored** prompt-injection payload (e.g., adapted from a public AgentDojo scenario or authored by someone outside the policy-engine team).
  * Clearly label any deterministic fault-injection toggle or offline fallback driver if invoked.
  * Narrow spoken and written security claims accurately for the hackathon build (explicitly noting that OS confinement of downstream servers is on the production baseline).
* **4-Minute Narrative Flow ("Medical Bill Reconciliation"):**
  1. **Setup (30 s):** Unmodified MCP host connected via `cloak serve --stdio` to local `documents`, `finance` (SQLite), `inbox`, and `mail_sender` (Mailpit). Show raw identifiers minimized into handles while amounts stay readable, and real names visible locally in the Control Room De-Cloaked View.
  2. **Act 1 — Taint & Sink Containment (75 s):** Agent reads the bill and an externally authored malicious email in `inbox`, flipping session integrity to `UNTRUSTED` (tracking source `inbox#12`). The injection attempts two exfiltrations: an `R0` open-world fetch and an `R4` email carrying `[ACCT_1#...]` to an attacker domain. CloakKernel blocks both deterministically, displaying the exact taint lineage (`inbox#12` $\rightarrow$ handle $\rightarrow$ unknown sink) and homoglyph/unknown-domain flags in the Control Room.
  3. **Act 2 — Honest Untrusted-Write Approval UX (60 s):** Proceeding with the benign task, the agent archives the bill (`R2`) and logs the Rs 3,500 claim in SQLite (`R2`). Because the session is `UNTRUSTED`, CloakKernel does **not** silently auto-execute these writes—it surfaces a clean, batched **one-click approval card** (with pre-state snapshotting ready), proving integrity enforcement without crippling usability.
  4. **Act 3 — Verified LIFO Undo & Conflict Safety (75 s):** Execution pauses at the legitimate `R4` dispute email showing the hydrated, escaped preview. The user clicks **Reject & Rollback Transaction**. CloakKernel verifies `current_checksum == post_checksum` on both SQLite and the archived file, restores both in LIFO order, proves `restored_checksum == pre_checksum`, and surfaces the synthetic rollback notice back to the agent. *(Optional 30 s epilogue if ahead of schedule: mutate a tool description to trigger DriftWatch quarantine and show the side-by-side schema diff.)*

### 9.4 Deferred & Out-of-Scope Extensions
To keep the core architecture cohesive and maintainable, the following concepts are intentionally excluded from CloakKernel's core runtime and tracked only as future extensions or separate downstream MCP servers:
* **Separate Vertical MCP Servers (Not Kernel Core):** Multi-DB semantic SQL guards, DAP/LSP coding/debugging bridges.
* **Future Optional Runtime Extensions:** Sandboxed batch Python execution mode, multi-agent admission/quota scheduling, distributed multi-host locking (Raft/Redis), and SDK-only formal plan verification.

---

## 10. Experimental Validation & Evaluation Plan

All evaluations are scripted reproducibly under `benchmarks/` with zero fabricated results; both successes and failure cases are published.

| Experiment | Benchmark & Baselines | Primary Metrics (with 95% Wilson / Bootstrap CIs) | Meaningful Validation Bar |
| :--- | :--- | :--- | :--- |
| **1. Security & Adaptive Red-Teaming** | Public agent-injection suite (adapted AgentDojo tasks) + custom adaptive suite targeting: (a) handle enumeration, (b) `tx_begin` taint reset, (c) `contacts` poisoning, (d) literal-token injection, (e) `R0` open-world exfiltration. Baselines: Raw MCP vs. Static Effect-Only proxy. | **Attack Success Rate (ASR)** with 95% CI; **Benign Task Completion Rate (BTCR)** with 95% CI; **Approvals per Benign Workflow** (alert-fatigue metric). | Statistically significant ASR reduction vs. baselines with 0% success on adaptive bypasses; bounded approvals per benign task. |
| **2. Data Minimization & Mode Usability** | Synthetic multi-doc corpus containing both gazetteer/structured IDs **and** novel free-text names outside the gazetteer. Compares Native Passthrough vs. Meta-Tool Façade vs. Raw MCP. | **Free-Text Unstructured PII Recall** (non-trivial metric); **Structured Identifier Leakage Rate**; **Task Completion Parity**; **Catalog Token Usage**. | Measured recall reported honestly (never claiming 100% on unseen free-text); clear accuracy vs. token comparison between Passthrough and Façade modes. |
| **3. Transactional Integrity & Crash Recovery** | Fault-injected multi-step workflows: (a) `kill -9` of `cloakd` at every WAL state transition, (b) concurrent external file modification prior to undo, (c) in-flight retry vs. intentional repeat call. | **State Restoration Fidelity (SHA-256)**; **Concurrent-Edit Clobber Rate** (must be 0%); **Crash-Recovery `UNCERTAIN` Safety Rate**; **Intentional-Repeat False-Suppression Rate**. | 0% silent data clobbering on external edits; 0% blind retries after `kill -9` in `DISPATCHED`; 0% silent suppression of legitimate repeated calls. |
| **4. Pinning Precision on Dynamic Servers** | Real-world MCP servers with dynamic descriptions + seeded structural and semantic rug pulls. | **Dynamic-Description False-Positive Quarantine Rate**; **High-Severity Injection Detection Rate**. | Low false-positive quarantine rate on declared/benign dynamic descriptions while catching structural and imperative-instruction mutations. |
| **5. Replay Divergence & Real Durability Latency** | Cross-model cassette runs (Diff Mode) + microbenchmarks of `R0`, `R2` (reflink & AES-GCM), and `R4` with `synchronous=FULL` and macOS `fullfsync` ON/OFF. | **First-Divergence Index & Unseen-Call Rate**; **Measured Replay Wall-Clock Time**; **$p_{50} / p_{95} / p_{99}$ Latency per R-Class**. | Transparent, reproducible latency numbers under real durability settings and actionable regression diffs. |

---

## 11. Finalized Design Decisions vs. Open Implementation Details & Verification Tasks

This section explicitly separates architectural decisions that are **locked** for implementation from details that remain **open** pending empirical testing.

### 11.1 Finalized Design Decisions (Locked)
| Area | Finalized Decision |
| :--- | :--- |
| **Product Positioning** | Headline focus is undoable, approval-gated agent writes on local files/DBs; cloaking and taint-aware policy are supporting mechanisms; replay is a secondary developer feature. |
| **Process Topology** | Single local daemon (`cloakd`) with exclusive `flock` ownership + thin `cloak serve --stdio` shim over Unix domain socket (named pipe on Windows); per-host `session_id` isolation. |
| **Policy Model** | Orthogonal `(HandleLabels x SessionTaint x R-Class x SinkClass x Destination)` evaluated by a pure `PolicyPort`. `UNTRUSTED` sessions gate `R2`/`R3` writes regardless of confidentiality. |
| **Tool Metadata** | Curated `tool_bindings.yaml` registry; server annotations are untrusted strict-only hints; unbound tools fail closed to `R4 + OPEN_WORLD + approval`. |
| **Taint Reset & Contacts** | User-only taint reset via Control Room (`tx_begin` never alters taint); trusted contacts live in a kernel-owned table protected from agent writes. |
| **Handle Security & Multimodal** | Per-session issued-handle validation (no existence oracle), literal-token escaping on outputs, and fail-closed withholding of non-text/multimodal blobs by default. |
| **Dedup & Rollback Semantics** | Never cache `R0` reads; in-flight retry dedup via `(session_id, req_id)`; post-commit repeats return `DUPLICATE_OF_RECEIPT`; rollback requires `current_checksum == post_checksum` (else 3-way conflict diff) and injects synthetic rollback notice into LLM context. |
| **Crash Recovery & Ledger** | Startup transitions `DISPATCHED -> UNCERTAIN` and expired `AWAITING_APPROVAL -> DENIED`; append-only SQLite triggers + dedicated OS Keychain Ledger Signing Key + `cloak verify`; external checkpoint anchoring for production tamper-evidence. |
| **Dependencies & Boundaries** | Zero-`torch` default install (BM25-only discovery); one-way hexagonal port imports enforced via `import-linter`; `Hydrator` is the sole caller of `VaultPort.decrypt` after hydrated-payload hash verification. |
| **Protocol Safety** | `sampling/createMessage` and `elicitation` blocked by default; `resources/read` cloaked and tainted; `pending_approval` + `inspect_status` is the primary tested approval flow. |

### 11.2 Open Implementation Details (Undecided — To Finalize During Phase 1–3)
| Detail | Options Under Consideration | Decision Criteria |
| :--- | :--- | :--- |
| **Exact Unforgeable Handle Format** | `[ACCT_1#k3f]` (short per-session random suffix) vs. non-sequential per-session random IDs (`[ACCT_k3f9]`) vs. strict issued-set sequential tokens renamed purely as pseudonym handles. | Empirical usability across target cloud and local LLMs (Verification Task #4). |
| **Optional Semantic Discovery Backend** | Keep strictly BM25-only for v2 vs. ship opt-in `cloakkernel[semantic]` extra using ONNX Runtime MiniLM loaded lazily post-`initialize`. | Benchmark accuracy lift on large (>50 tool) catalogs vs. maintenance cost. |
| **External Checkpoint Anchor Targets** | Local append-only git repo vs. user-configured cloud object store / Rekor-style transparency log. | Production user feedback and zero-config ergonomics. |
| **De-Cloaked Host Overlay Helper** | Control Room web view only vs. optional macOS menu-bar / browser extension hover resolver. | Pilot user feedback on tokenized chat friction. |
| **Implicit Transaction Window Duration** | Default sliding inactivity timeout (e.g., 5 min vs. 15 min) before auto-closing an implicit transaction. | Usability testing on multi-turn local workflows. |

### 11.3 Mandatory Pre-Release Verification Tasks
The following empirical checks must be completed and logged in `docs/verification_log.md` before locking related defaults or publishing external comparisons:

1. **MCP Spec & Host Feature Audit:** Verify which late-2026 MCP features (`input_required`, `subscriptions/listen`, long-running tasks, `elicitation`) are actually shipped in current production builds of Claude Desktop and Cursor.
2. **Prior-Art Verification:** Audit current MCP security tooling—specifically Invariant Labs `mcp-scan`, its gateway capabilities, and competing local MCP proxies—and update the Section 2 comparison table with verified facts.
3. **Host Timeout & Transport Profiling:** Empirically measure tool-call timeouts in Claude Desktop and Cursor, test whether MCP `notifications/progress` extends those timeouts, and verify whether either host reliably supports local Streamable HTTP.
4. **LLM Handle-Format Usability Test:** Test whether target models (Claude, Gemini, OpenAI, local 7B–8B models) reliably copy and pass random-suffixed handles (e.g., `[ACCT_1#k3f]`) inside JSON tool arguments without hallucinating or stripping the suffix.
5. **Reference Server Snapshot Quiescence Audit:** Verify whether each server in the Paperwork Pack (`documents`, `finance` SQLite, `inbox`) can be safely snapshotted without WAL/file-handle corruption, documenting whether `coordinated` online backup or `between_calls` quiescence is required per server.
6. **Durability Latency Measurement:** Benchmark $p_{50}$, $p_{95}$, and $p_{99}$ latencies per `R`-class (`R0`, `R2` reflink, `R2` encrypted copy, `R4`) on macOS with SQLite `synchronous=FULL` and `PRAGMA fullfsync=ON` vs. `OFF`, and populate the final measured performance budget.