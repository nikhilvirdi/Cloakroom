export type ArchitectureNodeId =
  | 'human'
  | 'host_a'
  | 'host_b'
  | 'shim_a'
  | 'shim_b'
  | 'listener'
  | 'control_room'
  | 'ledger'
  | 'vault'
  | 'pipeline'
  | 'registry_port'
  | 'policy_port'
  | 'hydrator_gate'
  | 'dispatcher_port'
  | 'snapshot_port'
  | 'snapshots'
  | 'inbox'
  | 'mail_sender'
  | 'documents'
  | 'finance';

export type StatusTone = 'neutral' | 'accent' | 'caution';

export type Point = readonly [number, number];

export interface ArchitectureZone {
  readonly id: 'cloakd' | 'isolated_ports' | 'downstream';
  readonly title: string;
  readonly subtitleLines?: readonly string[];
  readonly statusTag?: string;
  readonly statusTone?: StatusTone;
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
  readonly fill: string;
}

export interface ArchitectureNode {
  readonly id: ArchitectureNodeId;
  readonly title: string;
  readonly lines: readonly string[];
  readonly statusLine?: string;
  readonly statusTone?: StatusTone;
  readonly boundary: string;
  readonly roleSummary: string;
  readonly directNeighborsSummary: string;
  readonly x: number;
  readonly y: number;
  readonly width: number;
  readonly height: number;
  readonly group: 'actor' | 'host' | 'shim' | 'kernel' | 'store' | 'port' | 'downstream';
  readonly tabOrder: number;
}

export interface PipelineStageItem {
  readonly index: number;
  readonly label: string;
  readonly title: string;
  readonly detail: string;
  readonly y: number;
  readonly height: number;
}

export interface ArchitectureEdge {
  readonly id: string;
  readonly from: ArchitectureNodeId;
  readonly to: ArchitectureNodeId;
  readonly bidirectional?: boolean;
  readonly points: readonly Point[];
  readonly idlePoints?: readonly Point[];
  readonly label?: string;
  readonly labelLines?: readonly string[];
  readonly labelPos?: Point;
  readonly labelAnchor?: 'start' | 'middle' | 'end';
  readonly labelMono?: boolean;
  readonly arrowStart?: boolean;
  readonly arrowEnd?: boolean;
  readonly kind: 'prompt' | 'ipc' | 'oob' | 'ledger' | 'vault' | 'port' | 'dispatch' | 'snapshot';
}

export interface PacketTravel {
  readonly edgeId: string;
  readonly reverse?: boolean;
}

export interface ExecutionStep {
  readonly id: string;
  readonly traceName: string;
  readonly stageLabel: string;
  readonly statusText: string;
  readonly statusTone: StatusTone;
  readonly summary: string;
  readonly activeNodes: readonly ArchitectureNodeId[];
  readonly activeStageIndex?: number;
  readonly activeEdges: readonly string[];
  readonly packets: readonly PacketTravel[];
  readonly durationMs: number;
}

export const DIAGRAM_VIEWBOX = {
  width: 1156,
  height: 518,
} as const;

export const ARCHITECTURE_ZONES: readonly ArchitectureZone[] = [
  {
    id: 'cloakd',
    title: 'Single Local Deterministic Execution Kernel',
    statusTag: 'TRUSTED, NO LLM',
    statusTone: 'accent',
    x: 408,
    y: 8,
    width: 526,
    height: 502,
    fill: 'rgba(255, 255, 255, 0.018)',
  },
  {
    id: 'isolated_ports',
    title: 'Isolated Ports',
    subtitleLines: ['One-Way Imports', 'via import-linter'],
    x: 684,
    y: 144,
    width: 144,
    height: 356,
    fill: 'rgba(255, 255, 255, 0.022)',
  },
  {
    id: 'downstream',
    title: 'Downstream MCP Servers',
    subtitleLines: ['Pinned, OS-Confined', 'in Prod Baseline'],
    x: 974,
    y: 144,
    width: 176,
    height: 356,
    fill: 'rgba(255, 255, 255, 0.018)',
  },
] as const;

// Evenly distributes all 9 stage keywords without numeric prefixes across Pipeline body (y: 194 to 487).
export const PIPELINE_STAGES: readonly PipelineStageItem[] = [
  {
    index: 1,
    label: 'Pin',
    title: 'Pin Verification',
    detail: 'Verify tool schema and description digest against RegistryPort pins before execution.',
    y: 194,
    height: 29,
  },
  {
    index: 2,
    label: 'Dedup',
    title: 'Idempotency & Dedup',
    detail:
      'Reject post-commit R2 to R4 duplicates and replay in-flight WAL entries from ledger.db.',
    y: 227,
    height: 29,
  },
  {
    index: 3,
    label: 'Handles',
    title: 'Handle Validation',
    detail: 'Confirm every opaque token belongs to the active session_id (zero existence oracle).',
    y: 260,
    height: 29,
  },
  {
    index: 4,
    label: 'Policy',
    title: 'Deterministic Policy',
    detail: 'PolicyPort evaluates sink class, taint lineage, and reversibility class cleanly.',
    y: 293,
    height: 29,
  },
  {
    index: 5,
    label: 'Gate',
    title: 'Out-of-Band Gate',
    detail: 'Pause state-changing or tainted egress until approved via Out-of-Band Control Room.',
    y: 326,
    height: 29,
  },
  {
    index: 6,
    label: 'Snapshot',
    title: 'Pre-State Snapshot',
    detail: 'Capture CoW reflink or AES-GCM restore point in snapshots/ before R2 mutations.',
    y: 359,
    height: 29,
  },
  {
    index: 7,
    label: 'Hydrate/Dispatch',
    title: 'Hydrate & Dispatch',
    detail: 'Hydrator Gate verifies hash and decrypts secrets strictly for DispatcherPort egress.',
    y: 392,
    height: 29,
  },
  {
    index: 8,
    label: 'WAL',
    title: 'Signed WAL Commit',
    detail: 'Append durable transition, pre/post checksums, and signed checkpoint to ledger.db.',
    y: 425,
    height: 29,
  },
  {
    index: 9,
    label: 'Cloak',
    title: 'Response Cloaking',
    detail: 'Redact PII and secrets into opaque handles, attach taint tags, and strip raw paths.',
    y: 458,
    height: 29,
  },
] as const;

export const ARCHITECTURE_NODES: readonly ArchitectureNode[] = [
  {
    id: 'human',
    title: 'Human User',
    lines: ['Operator'],
    boundary: 'Local operator',
    roleSummary:
      'Sends prompts to untrusted MCP hosts and exercises independent approval, context reset, and undo directly over the Out-of-Band Control Room.',
    directNeighborsSummary:
      'Prompt to MCP Hosts | Out-of-Band Control Room (Approvals, Reset, Undo)',
    x: 6,
    y: 274,
    width: 68,
    height: 66,
    group: 'actor',
    tabOrder: 1,
  },
  {
    id: 'host_a',
    title: 'MCP Host A',
    lines: ['Claude Desktop'],
    statusLine: 'UNTRUSTED ZONE',
    statusTone: 'caution',
    boundary: 'Untrusted MCP host',
    roleSummary:
      'Untrusted LLM runtime that sees only opaque handles and cloaked tool results; never holds credentials, raw vault keys, or direct downstream sockets.',
    directNeighborsSummary: 'Human User (Prompt) <-> stdio <-> cloak serve --stdio (Shim A)',
    x: 114,
    y: 218,
    width: 120,
    height: 74,
    group: 'host',
    tabOrder: 2,
  },
  {
    id: 'host_b',
    title: 'MCP Host B',
    lines: ['Cursor / CLI'],
    statusLine: 'UNTRUSTED ZONE',
    statusTone: 'caution',
    boundary: 'Untrusted MCP host',
    roleSummary:
      'Independent untrusted coding client isolated by session_id; shares the single local kernel without cross-session handle or vault leakage.',
    directNeighborsSummary: 'Human User (Prompt) <-> stdio <-> cloak serve --stdio (Shim B)',
    x: 114,
    y: 330,
    width: 120,
    height: 74,
    group: 'host',
    tabOrder: 3,
  },
  {
    id: 'shim_a',
    title: 'cloak serve --stdio',
    lines: ['Thin Shim'],
    boundary: 'Thin IPC shim',
    roleSummary:
      'Stateless JSON-RPC stdio bridge for MCP Host A; keeps stdout strictly JSON-RPC and forwards frames over user-owned UDS (0600) or named pipe.',
    directNeighborsSummary: 'MCP Host A (stdio) <-> UDS (0600) <-> UDS / Named Pipe Listener',
    x: 266,
    y: 223,
    width: 108,
    height: 64,
    group: 'shim',
    tabOrder: 4,
  },
  {
    id: 'shim_b',
    title: 'cloak serve --stdio',
    lines: ['Thin Shim'],
    boundary: 'Thin IPC shim',
    roleSummary:
      'Stateless JSON-RPC stdio bridge for MCP Host B; auto-connects to the single cloakd listener so concurrent hosts never race on local state.',
    directNeighborsSummary: 'MCP Host B (stdio) <-> UDS (0600) <-> UDS / Named Pipe Listener',
    x: 266,
    y: 335,
    width: 108,
    height: 64,
    group: 'shim',
    tabOrder: 5,
  },
  {
    id: 'listener',
    title: 'UDS / Named Pipe Listener',
    lines: ['Session Mux', '+ Peer Cred'],
    boundary: 'cloakd ingress',
    roleSummary:
      'Verifies OS peer UID (SO_PEERCRED / getpeereid), blocks protocol sampling/elicitation capabilities, and multiplexes frames per isolated session_id.',
    directNeighborsSummary: 'Both Thin Shims (UDS 0600) <-> Staged Request Pipeline',
    x: 418,
    y: 252,
    width: 96,
    height: 124,
    group: 'kernel',
    tabOrder: 6,
  },
  {
    id: 'control_room',
    title: 'Out-of-Band Control Room',
    lines: ['FastAPI + SSE', 'Escaped UI, De-Cloaked', 'Approvals + Undo'],
    statusTone: 'accent',
    boundary: 'cloakd control plane',
    roleSummary:
      'Loopback web surface outside every LLM prompt context with Origin/CSRF guards and strict textContent rendering for human approvals and 1-click undo.',
    directNeighborsSummary: 'Human User (OOB Approvals, Reset, Undo) <-> ledger.db',
    x: 418,
    y: 38,
    width: 144,
    height: 90,
    group: 'kernel',
    tabOrder: 7,
  },
  {
    id: 'ledger',
    title: 'ledger.db',
    lines: ['SQLite WAL + triggers', 'Signed Checkpoints'],
    boundary: 'Durable WAL ledger',
    roleSummary:
      'Append-only write-ahead transaction journal recording every stage transition, signed chain hash, dedup key, pre/post checksum, and rollback entry.',
    directNeighborsSummary: 'Out-of-Band Control Room <-> Staged Request Pipeline',
    x: 584,
    y: 38,
    width: 132,
    height: 90,
    group: 'store',
    tabOrder: 8,
  },
  {
    id: 'vault',
    title: 'vault.db',
    lines: ['Envelope AES-256-GCM', 'OS Keychain MK'],
    boundary: 'Encrypted secret vault',
    roleSummary:
      'Encrypted handle store keyed by the OS keychain master key; unreadable by MCP hosts, Control Room templates, or unprivileged ports.',
    directNeighborsSummary: 'Sole decrypt link -> Hydrator Gate',
    x: 774,
    y: 38,
    width: 146,
    height: 90,
    group: 'store',
    tabOrder: 9,
  },
  {
    id: 'pipeline',
    title: 'Staged Request Pipeline',
    lines: ['9 Deterministic Stages'],
    boundary: 'cloakd execution core',
    roleSummary:
      'Deterministic composition root executing Pin, Dedup, Handles, Policy, Gate, Snapshot, Hydrate/Dispatch, WAL, and Cloak in strict order.',
    directNeighborsSummary:
      'Listener, ledger.db, Registry/Policy/Hydrator/Dispatcher/Snapshot Ports',
    x: 532,
    y: 144,
    width: 138,
    height: 356,
    group: 'kernel',
    tabOrder: 10,
  },
  {
    id: 'registry_port',
    title: 'RegistryPort',
    lines: ['Bindings + Pins'],
    boundary: 'Isolated port',
    roleSummary:
      'Resolves bound tools and enforces Tier-1/Tier-2 DriftWatch schema pins, quarantining unapproved downstream tool definition changes.',
    directNeighborsSummary: 'Staged Request Pipeline (Pin)',
    x: 696,
    y: 202,
    width: 120,
    height: 50,
    group: 'port',
    tabOrder: 11,
  },
  {
    id: 'policy_port',
    title: 'PolicyPort',
    lines: ['Pure Evaluator'],
    boundary: 'Isolated port',
    roleSummary:
      'Side-effect-free evaluator combining reversibility class (R0 to R4), sink class, taint lineage, and declassification grants into ALLOW, GATE, or DENY.',
    directNeighborsSummary: 'Staged Request Pipeline (Policy)',
    x: 696,
    y: 261,
    width: 120,
    height: 50,
    group: 'port',
    tabOrder: 12,
  },
  {
    id: 'hydrator_gate',
    title: 'Hydrator Gate',
    lines: ['Sole Vault decrypt'],
    statusTone: 'accent',
    boundary: 'Isolated port, sole decrypt',
    roleSummary:
      'Single architectural boundary permitted to call vault.db decrypt(); recomputes and verifies expected hydrated_hash before dispatch.',
    directNeighborsSummary:
      'vault.db -> Hydrator Gate <-> Staged Request Pipeline (Hydrate/Dispatch)',
    x: 696,
    y: 320,
    width: 120,
    height: 50,
    group: 'port',
    tabOrder: 13,
  },
  {
    id: 'dispatcher_port',
    title: 'DispatcherPort',
    lines: ['Lazy Cred Spawn'],
    boundary: 'Isolated port',
    roleSummary:
      'Spawns downstream MCP child processes lazily with per-server keychain secrets, enforces timeouts without blind write retries, and returns raw outputs to Cloak.',
    directNeighborsSummary: 'Staged Request Pipeline <-> Hydrated Args <-> Downstream MCP Servers',
    x: 696,
    y: 379,
    width: 120,
    height: 50,
    group: 'port',
    tabOrder: 14,
  },
  {
    id: 'snapshot_port',
    title: 'SnapshotPort',
    lines: ['CoW / AES-GCM'],
    boundary: 'Isolated port',
    roleSummary:
      'Captures pre-state restore points before R2 mutations and performs LIFO checksum-verified rollbacks without overwriting unrecorded external changes.',
    directNeighborsSummary: 'Staged Request Pipeline (Snapshot) <-> snapshots/',
    x: 696,
    y: 438,
    width: 120,
    height: 50,
    group: 'port',
    tabOrder: 15,
  },
  {
    id: 'snapshots',
    title: 'snapshots/',
    lines: ['0700, Reflink', 'Encrypted, TTL'],
    boundary: 'Local snapshot store',
    roleSummary:
      'Restricted 0700 storage directory holding copy-on-write reflinks or AES-GCM pre-state archives with automatic TTL expiration after transaction window.',
    directNeighborsSummary: 'SnapshotPort <-> snapshots/',
    x: 838,
    y: 428,
    width: 88,
    height: 70,
    group: 'store',
    tabOrder: 16,
  },
  {
    id: 'inbox',
    title: 'inbox',
    lines: ['Local Mail'],
    statusLine: 'R0: UNTRUSTED Source',
    statusTone: 'caution',
    boundary: 'Downstream MCP server',
    roleSummary:
      'Read-only mail source tagged as UNTRUSTED; outbound responses are always scrubbed for secrets and taint-marked inside Stage Cloak.',
    directNeighborsSummary: 'DispatcherPort <-> Hydrated Args <-> inbox',
    x: 988,
    y: 202,
    width: 148,
    height: 66,
    group: 'downstream',
    tabOrder: 17,
  },
  {
    id: 'mail_sender',
    title: 'mail_sender',
    lines: ['SMTP'],
    statusLine: 'R4: EXTERNAL_RECIPIENT',
    statusTone: 'caution',
    boundary: 'Downstream MCP server',
    roleSummary:
      'Irreversible external sink (R4); always requires policy clearance and explicit Out-of-Band Control Room authorization when tainted or targeting unapproved recipients.',
    directNeighborsSummary: 'DispatcherPort <-> Hydrated Args <-> mail_sender',
    x: 988,
    y: 279,
    width: 148,
    height: 66,
    group: 'downstream',
    tabOrder: 18,
  },
  {
    id: 'documents',
    title: 'documents',
    lines: ['FS'],
    statusLine: 'R0 / R2: LOCAL_CLOSED',
    statusTone: 'neutral',
    boundary: 'Downstream MCP server',
    roleSummary:
      'Workspace filesystem server supporting reversible R2 mutations backed by pre-state CoW/encrypted snapshots and post-checksum verification on undo.',
    directNeighborsSummary: 'DispatcherPort <-> Hydrated Args <-> documents',
    x: 988,
    y: 356,
    width: 148,
    height: 66,
    group: 'downstream',
    tabOrder: 19,
  },
  {
    id: 'finance',
    title: 'finance',
    lines: ['SQLite'],
    statusLine: 'R0 / R2: LOCAL_CLOSED',
    statusTone: 'neutral',
    boundary: 'Downstream MCP server',
    roleSummary:
      'Local SQLite financial store isolated behind R0/R2 policy controls, opaque handle hydration, and snapshot-backed transaction undo.',
    directNeighborsSummary: 'DispatcherPort <-> Hydrated Args <-> finance',
    x: 988,
    y: 433,
    width: 148,
    height: 66,
    group: 'downstream',
    tabOrder: 20,
  },
] as const;

export const BRANCH_JUNCTIONS: readonly Point[] = [
  [94, 307],
  [954, 404],
] as const;

export const ARCHITECTURE_EDGES: readonly ArchitectureEdge[] = [
  {
    id: 'human_oob',
    from: 'human',
    to: 'control_room',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [40, 274],
      [40, 82],
      [418, 82],
    ],
    labelLines: ['Out-of-Band Approvals,', 'Clean-Context Reset, Undo'],
    labelPos: [229, 60],
    labelAnchor: 'middle',
    kind: 'oob',
  },
  {
    id: 'human_host_a',
    from: 'human',
    to: 'host_a',
    arrowEnd: true,
    points: [
      [74, 307],
      [94, 307],
      [94, 255],
      [114, 255],
    ],
    label: 'Prompt',
    labelPos: [94, 234],
    labelAnchor: 'middle',
    kind: 'prompt',
  },
  {
    id: 'human_host_b',
    from: 'human',
    to: 'host_b',
    arrowEnd: true,
    points: [
      [74, 307],
      [94, 307],
      [94, 367],
      [114, 367],
    ],
    idlePoints: [
      [94, 307],
      [94, 367],
      [114, 367],
    ],
    kind: 'prompt',
  },
  {
    id: 'host_a_shim',
    from: 'host_a',
    to: 'shim_a',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [234, 255],
      [266, 255],
    ],
    label: 'stdio',
    labelPos: [250, 246],
    labelAnchor: 'middle',
    labelMono: true,
    kind: 'ipc',
  },
  {
    id: 'host_b_shim',
    from: 'host_b',
    to: 'shim_b',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [234, 367],
      [266, 367],
    ],
    label: 'stdio',
    labelPos: [250, 358],
    labelAnchor: 'middle',
    labelMono: true,
    kind: 'ipc',
  },
  {
    id: 'shim_a_listener',
    from: 'shim_a',
    to: 'listener',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [374, 255],
      [394, 255],
      [394, 294],
      [418, 294],
    ],
    label: 'UDS (0600)',
    labelPos: [376, 211],
    labelAnchor: 'middle',
    labelMono: true,
    kind: 'ipc',
  },
  {
    id: 'shim_b_listener',
    from: 'shim_b',
    to: 'listener',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [374, 367],
      [394, 367],
      [394, 336],
      [418, 336],
    ],
    label: 'UDS (0600)',
    labelPos: [376, 415],
    labelAnchor: 'middle',
    labelMono: true,
    kind: 'ipc',
  },
  {
    id: 'listener_pipeline',
    from: 'listener',
    to: 'pipeline',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [514, 314],
      [532, 314],
    ],
    kind: 'ipc',
  },
  {
    id: 'control_room_ledger',
    from: 'control_room',
    to: 'ledger',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [562, 82],
      [584, 82],
    ],
    kind: 'ledger',
  },
  {
    id: 'ledger_pipeline',
    from: 'ledger',
    to: 'pipeline',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [626, 128],
      [626, 144],
    ],
    kind: 'ledger',
  },
  {
    id: 'vault_hydrator',
    from: 'vault',
    to: 'hydrator_gate',
    arrowEnd: true,
    points: [
      [876, 128],
      [876, 345],
      [816, 345],
    ],
    kind: 'vault',
  },
  {
    id: 'pipeline_registry',
    from: 'pipeline',
    to: 'registry_port',
    bidirectional: true,
    arrowEnd: true,
    points: [
      [670, 227],
      [696, 227],
    ],
    kind: 'port',
  },
  {
    id: 'pipeline_policy',
    from: 'pipeline',
    to: 'policy_port',
    bidirectional: true,
    arrowEnd: true,
    points: [
      [670, 286],
      [696, 286],
    ],
    kind: 'port',
  },
  {
    id: 'pipeline_hydrator',
    from: 'pipeline',
    to: 'hydrator_gate',
    bidirectional: true,
    arrowStart: true,
    points: [
      [670, 345],
      [696, 345],
    ],
    kind: 'port',
  },
  {
    id: 'pipeline_dispatcher',
    from: 'pipeline',
    to: 'dispatcher_port',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [670, 404],
      [696, 404],
    ],
    kind: 'port',
  },
  {
    id: 'pipeline_snapshot',
    from: 'pipeline',
    to: 'snapshot_port',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [670, 463],
      [696, 463],
    ],
    kind: 'port',
  },
  {
    id: 'snapshot_port_store',
    from: 'snapshot_port',
    to: 'snapshots',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [816, 463],
      [838, 463],
    ],
    kind: 'snapshot',
  },
  // Unified 1-to-4 branching connector system from DispatcherPort via spine x=954.
  {
    id: 'dispatch_inbox',
    from: 'dispatcher_port',
    to: 'inbox',
    bidirectional: true,
    arrowStart: true,
    arrowEnd: true,
    points: [
      [816, 404],
      [954, 404],
      [954, 235],
      [988, 235],
    ],
    labelLines: ['Hydrated Args', '(Post-Policy + Snapshot)'],
    labelPos: [954, 118],
    labelAnchor: 'start',
    kind: 'dispatch',
  },
  {
    id: 'dispatch_mail',
    from: 'dispatcher_port',
    to: 'mail_sender',
    bidirectional: true,
    arrowEnd: true,
    points: [
      [816, 404],
      [954, 404],
      [954, 312],
      [988, 312],
    ],
    idlePoints: [
      [954, 312],
      [988, 312],
    ],
    kind: 'dispatch',
  },
  {
    id: 'dispatch_documents',
    from: 'dispatcher_port',
    to: 'documents',
    bidirectional: true,
    arrowEnd: true,
    points: [
      [816, 404],
      [954, 404],
      [954, 389],
      [988, 389],
    ],
    idlePoints: [
      [954, 404],
      [954, 389],
      [988, 389],
    ],
    kind: 'dispatch',
  },
  {
    id: 'dispatch_finance',
    from: 'dispatcher_port',
    to: 'finance',
    bidirectional: true,
    arrowEnd: true,
    points: [
      [816, 404],
      [954, 404],
      [954, 466],
      [988, 466],
    ],
    idlePoints: [
      [954, 404],
      [954, 466],
      [988, 466],
    ],
    kind: 'dispatch',
  },
] as const;

export const EXECUTION_STEPS: readonly ExecutionStep[] = [
  {
    id: 't1_ingress',
    traceName: 'Trace 01: Untrusted read & cloak',
    stageLabel: 'Ingress: stdio to UDS (0600)',
    statusText: 'Authenticated peer',
    statusTone: 'accent',
    summary:
      'Human prompt causes MCP Host A to invoke inbox.read via thin stdio shim and authenticated UDS (0600) session listener.',
    activeNodes: ['human', 'host_a', 'shim_a', 'listener', 'pipeline'],
    activeEdges: ['human_host_a', 'host_a_shim', 'shim_a_listener', 'listener_pipeline'],
    packets: [
      { edgeId: 'human_host_a' },
      { edgeId: 'host_a_shim' },
      { edgeId: 'shim_a_listener' },
      { edgeId: 'listener_pipeline' },
    ],
    durationMs: 1700,
  },
  {
    id: 't1_pin_policy',
    traceName: 'Trace 01: Untrusted read & cloak',
    stageLabel: 'Stages: Pin, Dedup, Policy',
    statusText: 'R0 read allowed',
    statusTone: 'accent',
    summary:
      'Pipeline verifies schema digest with RegistryPort, checks idempotency in ledger.db, and clears R0 read via PolicyPort.',
    activeNodes: ['pipeline', 'registry_port', 'ledger', 'policy_port'],
    activeStageIndex: 4,
    activeEdges: ['pipeline_registry', 'ledger_pipeline', 'pipeline_policy'],
    packets: [
      { edgeId: 'pipeline_registry' },
      { edgeId: 'ledger_pipeline', reverse: true },
      { edgeId: 'pipeline_policy' },
    ],
    durationMs: 1650,
  },
  {
    id: 't1_dispatch_inbox',
    traceName: 'Trace 01: Untrusted read & cloak',
    stageLabel: 'Stage: Hydrate/Dispatch to inbox',
    statusText: 'Dispatching R0',
    statusTone: 'neutral',
    summary:
      'DispatcherPort forwards verified read args to pinned inbox (Local Mail) while bypassing vault decryption.',
    activeNodes: ['pipeline', 'dispatcher_port', 'inbox'],
    activeStageIndex: 7,
    activeEdges: ['pipeline_dispatcher', 'dispatch_inbox'],
    packets: [{ edgeId: 'pipeline_dispatcher' }, { edgeId: 'dispatch_inbox' }],
    durationMs: 1600,
  },
  {
    id: 't1_wal_cloak',
    traceName: 'Trace 01: Untrusted read & cloak',
    stageLabel: 'Stages: WAL & Cloak',
    statusText: 'Cloaked + tainted',
    statusTone: 'accent',
    summary:
      'Pipeline writes signed receipt to ledger.db, wraps untrusted senders behind handles in Cloak, and returns safe payload to MCP Host A.',
    activeNodes: ['inbox', 'dispatcher_port', 'pipeline', 'ledger', 'listener', 'shim_a', 'host_a'],
    activeStageIndex: 9,
    activeEdges: [
      'dispatch_inbox',
      'pipeline_dispatcher',
      'ledger_pipeline',
      'listener_pipeline',
      'shim_a_listener',
      'host_a_shim',
    ],
    packets: [
      { edgeId: 'dispatch_inbox', reverse: true },
      { edgeId: 'pipeline_dispatcher', reverse: true },
      { edgeId: 'ledger_pipeline', reverse: true },
      { edgeId: 'listener_pipeline', reverse: true },
      { edgeId: 'shim_a_listener', reverse: true },
      { edgeId: 'host_a_shim', reverse: true },
    ],
    durationMs: 1900,
  },
  {
    id: 't2_ingress_policy',
    traceName: 'Trace 02: R4 egress & vault hydration',
    stageLabel: 'Stages: Handles & Policy',
    statusText: 'Tainted R4 egress',
    statusTone: 'caution',
    summary:
      'MCP Host B submits mail_sender request holding an opaque session handle; PolicyPort flags external R4 sink with session taint.',
    activeNodes: ['host_b', 'shim_b', 'listener', 'pipeline', 'registry_port', 'policy_port'],
    activeStageIndex: 4,
    activeEdges: [
      'host_b_shim',
      'shim_b_listener',
      'listener_pipeline',
      'pipeline_registry',
      'pipeline_policy',
    ],
    packets: [
      { edgeId: 'host_b_shim' },
      { edgeId: 'shim_b_listener' },
      { edgeId: 'listener_pipeline' },
      { edgeId: 'pipeline_policy' },
    ],
    durationMs: 1700,
  },
  {
    id: 't2_oob_gate',
    traceName: 'Trace 02: R4 egress & vault hydration',
    stageLabel: 'Stage: Gate (Out-of-Band Approval)',
    statusText: 'OOB approved',
    statusTone: 'accent',
    summary:
      'Pipeline halts at Gate; Human User reviews de-cloaked diff in Out-of-Band Control Room and records signed approval into ledger.db.',
    activeNodes: ['pipeline', 'ledger', 'control_room', 'human'],
    activeStageIndex: 5,
    activeEdges: ['ledger_pipeline', 'control_room_ledger', 'human_oob'],
    packets: [
      { edgeId: 'ledger_pipeline', reverse: true },
      { edgeId: 'control_room_ledger', reverse: true },
      { edgeId: 'human_oob', reverse: true },
      { edgeId: 'human_oob' },
      { edgeId: 'control_room_ledger' },
      { edgeId: 'ledger_pipeline' },
    ],
    durationMs: 2100,
  },
  {
    id: 't2_hydrate_dispatch',
    traceName: 'Trace 02: R4 egress & vault hydration',
    stageLabel: 'Stage: Hydrate/Dispatch via vault',
    statusText: 'Vault decrypted',
    statusTone: 'accent',
    summary:
      'Hydrator Gate performs sole decrypt from vault.db, validates hydrated_hash, and DispatcherPort sends Hydrated Args to mail_sender.',
    activeNodes: ['vault', 'hydrator_gate', 'pipeline', 'dispatcher_port', 'mail_sender'],
    activeStageIndex: 7,
    activeEdges: ['vault_hydrator', 'pipeline_hydrator', 'pipeline_dispatcher', 'dispatch_mail'],
    packets: [
      { edgeId: 'vault_hydrator' },
      { edgeId: 'pipeline_hydrator', reverse: true },
      { edgeId: 'pipeline_dispatcher' },
      { edgeId: 'dispatch_mail' },
    ],
    durationMs: 1850,
  },
  {
    id: 't2_commit_cloak',
    traceName: 'Trace 02: R4 egress & vault hydration',
    stageLabel: 'Stages: WAL & Cloak',
    statusText: 'Committed',
    statusTone: 'accent',
    summary:
      'SMTP receipt passes WAL checkpoint in ledger.db and response cloaking before returning over UDS to MCP Host B.',
    activeNodes: [
      'mail_sender',
      'dispatcher_port',
      'pipeline',
      'ledger',
      'listener',
      'shim_b',
      'host_b',
    ],
    activeStageIndex: 8,
    activeEdges: [
      'dispatch_mail',
      'pipeline_dispatcher',
      'ledger_pipeline',
      'listener_pipeline',
      'shim_b_listener',
      'host_b_shim',
    ],
    packets: [
      { edgeId: 'dispatch_mail', reverse: true },
      { edgeId: 'pipeline_dispatcher', reverse: true },
      { edgeId: 'ledger_pipeline', reverse: true },
      { edgeId: 'listener_pipeline', reverse: true },
      { edgeId: 'shim_b_listener', reverse: true },
      { edgeId: 'host_b_shim', reverse: true },
    ],
    durationMs: 1750,
  },
  {
    id: 't3_snapshot_prep',
    traceName: 'Trace 03: R2 snapshot & verified undo',
    stageLabel: 'Stage: Snapshot',
    statusText: 'Snapshot saved',
    statusTone: 'neutral',
    summary:
      'Before R2 write reaches documents (FS), SnapshotPort writes an encrypted CoW pre-state image into snapshots/ (0700).',
    activeNodes: ['host_a', 'shim_a', 'listener', 'pipeline', 'snapshot_port', 'snapshots'],
    activeStageIndex: 6,
    activeEdges: ['listener_pipeline', 'pipeline_snapshot', 'snapshot_port_store'],
    packets: [{ edgeId: 'pipeline_snapshot' }, { edgeId: 'snapshot_port_store' }],
    durationMs: 1650,
  },
  {
    id: 't3_dispatch_wal',
    traceName: 'Trace 03: R2 snapshot & verified undo',
    stageLabel: 'Stages: Hydrate/Dispatch & WAL',
    statusText: 'Checksum recorded',
    statusTone: 'accent',
    summary:
      'DispatcherPort writes updated document to documents (FS); WAL records pre/post state checksums inside ledger.db.',
    activeNodes: ['pipeline', 'dispatcher_port', 'documents', 'ledger'],
    activeStageIndex: 8,
    activeEdges: ['pipeline_dispatcher', 'dispatch_documents', 'ledger_pipeline'],
    packets: [
      { edgeId: 'pipeline_dispatcher' },
      { edgeId: 'dispatch_documents' },
      { edgeId: 'ledger_pipeline', reverse: true },
    ],
    durationMs: 1700,
  },
  {
    id: 't3_oob_undo',
    traceName: 'Trace 03: R2 snapshot & verified undo',
    stageLabel: 'Out-of-Band verified rollback',
    statusText: 'Rolled back',
    statusTone: 'caution',
    summary:
      'Human triggers Undo via Out-of-Band Control Room; ledger.db + SnapshotPort verify post_checksum and restore pre-state from snapshots/.',
    activeNodes: [
      'human',
      'control_room',
      'ledger',
      'pipeline',
      'snapshot_port',
      'snapshots',
      'dispatcher_port',
      'documents',
    ],
    activeStageIndex: 6,
    activeEdges: [
      'human_oob',
      'control_room_ledger',
      'ledger_pipeline',
      'pipeline_snapshot',
      'snapshot_port_store',
      'pipeline_dispatcher',
      'dispatch_documents',
    ],
    packets: [
      { edgeId: 'human_oob' },
      { edgeId: 'control_room_ledger' },
      { edgeId: 'ledger_pipeline' },
      { edgeId: 'snapshot_port_store', reverse: true },
      { edgeId: 'pipeline_dispatcher' },
      { edgeId: 'dispatch_documents' },
    ],
    durationMs: 2200,
  },
] as const;

export function getIncidentEdgeIds(nodeId: ArchitectureNodeId): ReadonlySet<string> {
  return new Set(
    ARCHITECTURE_EDGES.filter((edge) => edge.from === nodeId || edge.to === nodeId).map(
      (edge) => edge.id,
    ),
  );
}

export function getConnectedNodeIds(nodeId: ArchitectureNodeId): ReadonlySet<ArchitectureNodeId> {
  const connected = new Set<ArchitectureNodeId>([nodeId]);
  for (const edge of ARCHITECTURE_EDGES) {
    if (edge.from === nodeId) {
      connected.add(edge.to);
    } else if (edge.to === nodeId) {
      connected.add(edge.from);
    }
  }
  return connected;
}
