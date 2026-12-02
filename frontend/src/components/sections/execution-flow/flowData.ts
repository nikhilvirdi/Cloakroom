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
  readonly requiresApproval?: boolean;
}

export const DIAGRAM_VIEWBOX = {
  width: 1156,
  height: 518,
} as const;

export const ARCHITECTURE_ZONES: readonly ArchitectureZone[] = [
  {
    id: 'cloakd',
    title: 'Single-daemon execution kernel',
    statusTag: 'Local trust boundary',
    statusTone: 'accent',
    x: 408,
    y: 8,
    width: 526,
    height: 502,
    fill: 'rgba(255, 255, 255, 0.018)',
  },
  {
    id: 'isolated_ports',
    title: 'Ports and adapters',
    subtitleLines: ['Hexagonal architecture', 'One-way imports'],
    x: 684,
    y: 144,
    width: 144,
    height: 356,
    fill: 'rgba(255, 255, 255, 0.022)',
  },
  {
    id: 'downstream',
    title: 'Downstream MCP servers',
    subtitleLines: ['Configured stdio', 'server processes'],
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
    title: 'Structural pin verification',
    detail:
      'DriftWatch compares the schema and binding hash with the structural pin. It separately checks the normalized description hash for drift.',
    y: 194,
    height: 29,
  },
  {
    index: 2,
    label: 'Dedup',
    title: 'Semantic deduplication',
    detail:
      'The ledger checks a canonical request key for R2 to R4 mutations to prevent duplicate dispatch. R0 reads bypass deduplication.',
    y: 227,
    height: 29,
  },
  {
    index: 3,
    label: 'Handles',
    title: 'Session-bound handle validation',
    detail:
      'Kernel checks that handles were issued in the current session. Forged and out-of-session handles return the same unknown-handle error.',
    y: 260,
    height: 29,
  },
  {
    index: 4,
    label: 'Policy',
    title: 'Deterministic policy evaluation',
    detail:
      'Policy evaluates handle confidentiality, active taint and the binding’s sink and reversibility classes.',
    y: 293,
    height: 29,
  },
  {
    index: 5,
    label: 'Approval',
    title: 'Hash-bound authorization',
    detail:
      'Eligible R4 calls and other gated requests pause for an out-of-band decision. A hard denial stops the call before dispatch.',
    y: 326,
    height: 29,
  },
  {
    index: 6,
    label: 'Snapshot',
    title: 'Pre-state snapshot',
    detail:
      'Kernel captures the restore point for an R2 write before dispatch. Supported filesystems can use copy-on-write reflinks.',
    y: 359,
    height: 29,
  },
  {
    index: 7,
    label: 'Hydrate/Dispatch',
    title: 'Payload hydration and dispatch',
    detail:
      'Kernel journals dispatch, hydrates the bound payload and validates it against the original JSON Schema before sending it to the server.',
    y: 392,
    height: 29,
  },
  {
    index: 8,
    label: 'WAL',
    title: 'Signed WAL outcome',
    detail:
      'The ledger records the downstream outcome and, for successful supported R2 writes, a post-state checksum.',
    y: 425,
    height: 29,
  },
  {
    index: 9,
    label: 'Publish',
    title: 'Response pseudonymization',
    detail:
      'Kernel escapes literal tokens, replaces detected sensitive values with handles and tracks untrusted read origins. Blocked multimodal content is withheld.',
    y: 458,
    height: 29,
  },
] as const;

export const ARCHITECTURE_NODES: readonly ArchitectureNode[] = [
  {
    id: 'human',
    title: 'Human operator',
    lines: ['Operator'],
    boundary: 'Local operator',
    roleSummary:
      'Prompts go to the MCP host. The local operator separately resolves approvals and can reset tracked taint. The operator undo API handles eligible recovery.',
    directNeighborsSummary: 'MCP hosts and the local Control Room',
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
    statusLine: 'Untrusted host',
    statusTone: 'caution',
    boundary: 'Untrusted MCP host',
    roleSummary:
      'The host exchanges JSON-RPC with its stdio shim. Tool results cross the privacy filter before they enter the model context.',
    directNeighborsSummary: 'Operator prompts and shim A',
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
    statusLine: 'Untrusted host',
    statusTone: 'caution',
    boundary: 'Untrusted MCP host',
    roleSummary:
      'The second host shares the daemon with an independent MCP session. Handles resolve within the session that issued them.',
    directNeighborsSummary: 'Operator prompts and shim B',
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
    lines: ['Thin stdio shim'],
    boundary: 'Thin IPC shim',
    roleSummary:
      'The shim bridges JSON-RPC over stdio to the owner-only Unix domain socket or Windows named pipe.',
    directNeighborsSummary: 'MCP host A and the IPC listener',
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
    lines: ['Thin stdio shim'],
    boundary: 'Thin IPC shim',
    roleSummary:
      'A separate stdio process forwards the second host to the same daemon and leaves execution state in the kernel.',
    directNeighborsSummary: 'MCP host B and the IPC listener',
    x: 266,
    y: 335,
    width: 108,
    height: 64,
    group: 'shim',
    tabOrder: 5,
  },
  {
    id: 'listener',
    title: 'Local IPC listener',
    lines: ['Session mux', 'Peer credentials'],
    boundary: 'cloakd ingress',
    roleSummary:
      'The daemon verifies local IPC peers and multiplexes isolated sessions. The MCP adapter blocks sampling, elicitation and roots requests.',
    directNeighborsSummary: 'Both stdio shims and the request pipeline',
    x: 418,
    y: 252,
    width: 96,
    height: 124,
    group: 'kernel',
    tabOrder: 6,
  },
  {
    id: 'control_room',
    title: 'Out-of-band Control Room',
    lines: ['Loopback HTTP and SSE', 'Payload review', 'Operator approvals'],
    statusTone: 'accent',
    boundary: 'cloakd control plane',
    roleSummary:
      'The authenticated loopback interface shows exact hydrated approval payloads as text. Origin and CSRF checks guard operator writes.',
    directNeighborsSummary: 'Local operator and execution ledger',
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
    lines: ['SQLite WAL', 'Signed hash chain'],
    boundary: 'Durable WAL ledger',
    roleSummary:
      'The append-only journal records dispatch, outcomes and compensation. Each row links to the preceding hash and carries an Ed25519 signature.',
    directNeighborsSummary: 'Control Room and request pipeline',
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
    lines: ['AES-256-GCM', 'Keychain master key'],
    boundary: 'Encrypted secret vault',
    roleSummary:
      'Envelope encryption uses a data encryption key for authenticated encryption. The OS keychain master key wraps the vault’s key material.',
    directNeighborsSummary: 'Authorized payload hydration',
    x: 774,
    y: 38,
    width: 146,
    height: 90,
    group: 'store',
    tabOrder: 9,
  },
  {
    id: 'pipeline',
    title: 'Request pipeline',
    lines: ['Nine stages'],
    boundary: 'cloakd execution core',
    roleSummary:
      'Kernel runs the applicable stages in order, from pin verification through response publication.',
    directNeighborsSummary: 'IPC listener, ledger and port interfaces',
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
    lines: ['Bindings and pins'],
    boundary: 'Isolated port',
    roleSummary:
      'DriftWatch checks for tool rug pulls by comparing structural pins and description hashes. Schema drift and high-severity description changes trigger quarantine.',
    directNeighborsSummary: 'Request pipeline during pin verification',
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
    lines: ['Pure evaluator'],
    boundary: 'Isolated port',
    roleSummary:
      'The evaluator classifies a request as allow, require approval or hard deny. The egress checker also flags unknown domains and potential homoglyphs for review.',
    directNeighborsSummary: 'Request pipeline during policy evaluation',
    x: 696,
    y: 261,
    width: 120,
    height: 50,
    group: 'port',
    tabOrder: 12,
  },
  {
    id: 'hydrator_gate',
    title: 'Hydrator',
    lines: ['Verified payload'],
    statusTone: 'accent',
    boundary: 'Authorized hydration',
    roleSummary:
      'The hydrator resolves session handles for dispatch and recomputes the hash of the canonical payload before releasing the arguments.',
    directNeighborsSummary: 'Encrypted vault and request pipeline',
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
    lines: ['Pooled MCP clients'],
    boundary: 'Isolated port',
    roleSummary:
      'The client pool starts server processes on demand. It sends validated arguments and returns downstream results to the response filter.',
    directNeighborsSummary: 'Request pipeline and downstream MCP servers',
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
    lines: ['CoW or AES-GCM'],
    boundary: 'Isolated port',
    roleSummary:
      'Captures pre-state restore points before R2 mutations and performs LIFO checksum-verified rollbacks without overwriting unrecorded external changes.',
    directNeighborsSummary: 'Request pipeline and snapshot store',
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
    lines: ['Owner-only', 'Snapshot expiry'],
    boundary: 'Local snapshot store',
    roleSummary:
      'Owner-only storage holds snapshot manifests, reflinks where supported and encrypted copies. Snapshot retention is time-limited.',
    directNeighborsSummary: 'SnapshotPort',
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
    statusLine: 'R0, untrusted source',
    statusTone: 'caution',
    boundary: 'Downstream MCP server',
    roleSummary:
      'Published reads from the local mail server add an untrusted source to the session. The privacy filter processes the message before publication.',
    directNeighborsSummary: 'DispatcherPort',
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
    statusLine: 'R4, external recipient',
    statusTone: 'caution',
    boundary: 'Downstream MCP server',
    roleSummary:
      'Irreversible external sink (R4). Every request that clears policy requires explicit out-of-band human authorization before dispatch.',
    directNeighborsSummary: 'DispatcherPort',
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
    statusLine: 'R0 or R2, local closed',
    statusTone: 'neutral',
    boundary: 'Downstream MCP server',
    roleSummary:
      'Workspace filesystem server supporting reversible R2 mutations backed by pre-state CoW/encrypted snapshots and post-checksum verification on undo.',
    directNeighborsSummary: 'DispatcherPort',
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
    statusLine: 'R0 or R2, local closed',
    statusTone: 'neutral',
    boundary: 'Downstream MCP server',
    roleSummary:
      'Local SQLite financial store isolated behind R0/R2 policy controls, opaque handle hydration, and snapshot-backed transaction undo.',
    directNeighborsSummary: 'DispatcherPort',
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
    labelLines: ['Out-of-band authorization', 'Taint reset and operator undo'],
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
    label: 'Local IPC',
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
    label: 'Local IPC',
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
    labelLines: ['Hydrated arguments', 'After policy checks'],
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
    stageLabel: 'Stages: Pin & Policy',
    statusText: 'R0 read allowed',
    statusTone: 'accent',
    summary:
      'RegistryPort verifies the schema digest. The R0 read bypasses deduplication and PolicyPort allows the local read.',
    activeNodes: ['pipeline', 'registry_port', 'policy_port'],
    activeStageIndex: 4,
    activeEdges: ['pipeline_registry', 'pipeline_policy'],
    packets: [{ edgeId: 'pipeline_registry' }, { edgeId: 'pipeline_policy' }],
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
      'Pipeline writes signed receipt to ledger.db, replaces sensitive values with session handles, and returns the cloaked payload. Untrusted provenance taints the session.',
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
    statusText: 'R4 requires approval',
    statusTone: 'caution',
    summary:
      'MCP Host B uses a session handle for a trusted recipient. Policy evaluates the destination and session taint. This eligible R4 send still requires authorization.',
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
    statusText: 'Awaiting human approval',
    statusTone: 'caution',
    summary:
      'The operator reviews the exact payload and destination in the out-of-band Control Room. Dispatch remains paused until the operator decides.',
    activeNodes: ['pipeline', 'ledger', 'control_room', 'human'],
    activeStageIndex: 5,
    activeEdges: ['ledger_pipeline', 'control_room_ledger', 'human_oob'],
    packets: [
      { edgeId: 'ledger_pipeline', reverse: true },
      { edgeId: 'control_room_ledger', reverse: true },
      { edgeId: 'human_oob', reverse: true },
    ],
    requiresApproval: true,
    durationMs: 1700,
  },
  {
    id: 't2_approved',
    traceName: 'Trace 02: R4 egress & vault hydration',
    stageLabel: 'Stage: Gate (Out-of-Band Approval)',
    statusText: 'Human authorization recorded',
    statusTone: 'accent',
    summary:
      'The kernel verifies the signed decision binds the exact request and hydrated payload before it can proceed.',
    activeNodes: ['pipeline', 'ledger', 'control_room', 'human'],
    activeStageIndex: 5,
    activeEdges: ['ledger_pipeline', 'control_room_ledger', 'human_oob'],
    packets: [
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
      'After the durable DISPATCHED record, Hydrator Gate decrypts from vault.db and verifies the approved payload hash. DispatcherPort sends the verified arguments.',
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
    id: 't2_denied',
    traceName: 'Trace 02: R4 egress & vault hydration',
    stageLabel: 'Stage: Gate (Out-of-Band Approval)',
    statusText: 'Operator denied',
    statusTone: 'caution',
    summary:
      'The request stops at the gate. No payload is hydrated for dispatch and no mail is sent.',
    activeNodes: ['pipeline', 'ledger', 'control_room', 'human'],
    activeStageIndex: 5,
    activeEdges: ['ledger_pipeline', 'control_room_ledger', 'human_oob'],
    packets: [
      { edgeId: 'human_oob' },
      { edgeId: 'control_room_ledger' },
      { edgeId: 'ledger_pipeline' },
    ],
    durationMs: 2400,
  },
  {
    id: 't3_snapshot_prep',
    traceName: 'Trace 03: R2 snapshot & verified undo',
    stageLabel: 'Stage: Snapshot',
    statusText: 'Snapshot saved',
    statusTone: 'neutral',
    summary:
      'In a separate clean session, policy allows this local R2 write. SnapshotPort captures a reflink or encrypted pre-state in snapshots/ (0700).',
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
      'The kernel records DISPATCHED durably before the write and records the outcome and post-state checksum afterward.',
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
