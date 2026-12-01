# Dev B Task Status

**Developer:** Dev B  
**Track:** Durability, Runtime, Control Room & Harness

## Current Tasks

### Stage 1: Core Foundations

#### B-01: Append-Only WAL Ledger
**Status:** MERGED  
**Branch:** feature/dev-b/b01-wal-ledger  
**Description:** Implement signed ledger with crash recovery

#### B-02: Documents Server & Scripted Host
**Status:** MERGED  
**Branch:** feature/dev-b/b02-documents-scripted-host  
**Description:** Implement reference MCP server and test harness

### Stage 2: Snapshots & Daemon

#### B-03: Snapshots & LIFO Undo
**Status:** PR READY  
**Branch:** feature/dev-b/b03-snapshots-undo  
**Description:** Implement snapshot capture and rollback

#### B-04: cloakd Gateway & Protocol
**Status:** UNIT TESTED  
**Branch:** feature/dev-b/b04-daemon-shim-gateway  
**Description:** Implement daemon gateway with stdio shim

### Stage 3: Control Room & Pack

#### B-05: Hardened Control Room
**Status:** PR READY  
**Branch:** feature/dev-b/b05-control-room  
**Description:** Implement FastAPI control room with SSE

Notes for the integration owner (C-03):
- Contract change approved by the coordinator: `LedgerPort.recent_entries` (separate commit, recorded in `docs/DECISIONS.md`).
- Wiring needed from `pipeline/` (Dev C): pass `ControlRoomApprovals` as the `ApprovalResolver`; supply `TaintControl`, `PinSource`, `CardContextSource`, `Decloaker` (never called for SECRET handles), and `RollbackNotifier` (the pipeline needs a public way to queue a rollback notice for a session). Call `build_control_room(...)` from cloakd with a secret path under the run dir.
- Bootstrap secret: owner-only file, single use, 10 minute expiry, destroyed after 5 wrong guesses. Default listen address 127.0.0.1:8765 (loopback only).
- Static assets live in `src/cloakroom/controlroom/static/`; packaging must include them. The React app in `frontend/` is untouched and unwired.
- Verified on Windows, including a live browser pass over all four views.

#### B-06: Pack Servers & Init Wizard
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Implement paperwork pack and onboarding

### Stage 4: Replay & Evaluation

#### B-07: Cassette Replay & Latency Eval
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Implement replay server and latency benchmarks

### Stage 5: Post-MVP

#### B-08: Write-Path Optimization
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Optimize write performance

#### B-09: OS Confinement & Anchoring
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Implement OS-level confinement

#### B-10: Control Room UI Polish
**Status:** NOT STARTED  
**Branch:** —  
**Description:** Polish control room interface

---

**Last Updated:** [Date of C-00 integration]
