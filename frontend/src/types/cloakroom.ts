export const ENTITY_TYPES = [
  'PERSON',
  'ORG',
  'EMAIL',
  'PHONE',
  'ACCT',
  'GOVID',
  'MED_ID',
  'ADDR',
  'SECRET',
  'AMOUNT',
  'DATE',
  'QUANTITY',
] as const;

export type EntityType = (typeof ENTITY_TYPES)[number];

export const REVERSIBILITY_CLASSES = ['R0', 'R1', 'R2', 'R3', 'R4'] as const;
export type ReversibilityClass = (typeof REVERSIBILITY_CLASSES)[number];

export const SINK_CLASSES = [
  'LOCAL_CLOSED',
  'LOCAL_DEVICE',
  'OPEN_WORLD',
  'EXTERNAL_RECIPIENT',
] as const;
export type SinkClass = (typeof SINK_CLASSES)[number];

export type PolicyAction = 'ALLOW' | 'REQUIRE_APPROVAL' | 'HARD_DENY';

export type ApprovalStatus = 'pending' | 'approved' | 'denied' | 'expired';

export type PinStatus = 'OK' | 'LOW_SEVERITY_DRIFT' | 'QUARANTINED_SCHEMA_DRIFT';

export type WalStatus =
  | 'RESERVED'
  | 'AWAITING_APPROVAL'
  | 'APPROVED'
  | 'DISPATCHED'
  | 'COMMITTED'
  | 'UNCERTAIN'
  | 'FAILED'
  | 'COMPENSATED'
  | 'COMPENSATION_CONFLICT'
  | 'COMPENSATION_FAILED'
  | 'DENIED';

export type GatewayEventType =
  'discovery' | 'tool_call' | 'approval_requested' | 'approval_resolved' | 'error';

export type GatewayDecision =
  | 'allowed'
  | 'approved'
  | 'denied'
  | 'expired'
  | 'withheld'
  | 'hard_deny'
  | 'blocked_unknown_placeholders'
  | 'error';

export type DataSourceMode = 'mock' | 'live';

export interface VaultRevision {
  readonly generationId: string;
  readonly committedSeq: number;
}

export interface CatalogMetrics {
  readonly exposedTools: number;
  readonly totalTools: number;
  readonly exposedTokensApprox: number;
  readonly totalTokensApprox: number;
}

export interface SystemStatusSnapshot {
  readonly daemonStatus: 'online' | 'degraded' | 'offline';
  readonly bindAddress: string;
  readonly sessionId: string;
  readonly vaultRevision: VaultRevision;
  readonly catalog: CatalogMetrics;
  readonly pendingApprovalsCount: number;
  readonly quarantinedPinsCount: number;
  readonly policyRevision: string;
  readonly uptimeSeconds: number;
}

export interface LiveEventRecord {
  readonly id: string;
  readonly txId: string;
  readonly seqNo: number;
  readonly timestamp: string;
  readonly eventType: GatewayEventType;
  readonly toolId: string;
  readonly serverId: string;
  readonly reversibility: ReversibilityClass;
  readonly sink: SinkClass;
  readonly decision: GatewayDecision;
  readonly cloudPayloadPreview: string;
  readonly localMaskedPreview: string;
  readonly entityCount: number;
  readonly entitiesDetected: readonly EntityType[];
  readonly taintSources: readonly string[];
}

export interface ApprovalSummary {
  readonly approvalId: string;
  readonly entryId: string;
  readonly toolId: string;
  readonly serverId: string;
  readonly reversibility: ReversibilityClass;
  readonly sink: SinkClass;
  readonly policyAction: PolicyAction;
  readonly status: ApprovalStatus;
  readonly recipient: string | null;
  readonly isKnownContact: boolean;
  readonly destinationFlags: readonly string[];
  readonly identifierTiersExposed: readonly EntityType[];
  readonly payloadSha256: string;
  readonly hydratedSummary: string;
  readonly taintLineage: readonly string[];
  readonly expiresInSeconds: number;
  readonly createdAt: string;
  readonly pinStatus: PinStatus;
  readonly pinDiffPreview: string | null;
}

export interface PrivacyTierRule {
  readonly tier: 'identifiers' | 'contextual' | 'analytical';
  readonly mode: 'mandatory_mask' | 'mask' | 'preserve' | 'normalize';
  readonly editable: boolean;
  readonly entityTypes: readonly EntityType[];
  readonly description: string;
}

export interface FieldPolicyRule {
  readonly id: string;
  readonly serverId: string;
  readonly fieldPath: string;
  readonly action: 'mask' | 'withhold' | 'allow';
  readonly entityType: EntityType | null;
}

export interface VaultPolicySnapshot {
  readonly vaultGeneration: string;
  readonly keyCustodyBackend: string;
  readonly keyCustodyStatus: 'sealed' | 'rotation_pending' | 'uninitialized';
  readonly totalStoredEntities: number;
  readonly activeSessionHandles: number;
  readonly entityBreakdown: Readonly<Record<EntityType, number>>;
  readonly tiers: readonly PrivacyTierRule[];
  readonly fieldPolicies: readonly FieldPolicyRule[];
  readonly gazetteerEntryCount: number;
}

export interface CatalogToolSummary {
  readonly toolId: string;
  readonly serverId: string;
  readonly reversibility: ReversibilityClass;
  readonly sink: SinkClass;
  readonly pinStatus: PinStatus;
  readonly exposedInActiveSurface: boolean;
  readonly approxSchemaTokens: number;
  readonly schemaSha256: string;
  readonly bindingSha256: string;
}

export interface WalEntrySummary {
  readonly seqNo: number;
  readonly entryId: string;
  readonly txId: string;
  readonly sessionId: string;
  readonly toolId: string;
  readonly status: WalStatus;
  readonly reversibility: ReversibilityClass;
  readonly sink: SinkClass;
  readonly payloadSha256: string;
  readonly prevHash: string;
  readonly entryHash: string;
  readonly preSnapshotChecksum: string | null;
  readonly postSnapshotChecksum: string | null;
  readonly undoEligible: boolean;
  readonly recordedAt: string;
}

export interface ControlRoomSnapshot {
  readonly dataSource: DataSourceMode;
  readonly system: SystemStatusSnapshot;
  readonly liveEvents: readonly LiveEventRecord[];
  readonly approvals: readonly ApprovalSummary[];
  readonly vaultPolicy: VaultPolicySnapshot;
  readonly catalogTools: readonly CatalogToolSummary[];
  readonly walEntries: readonly WalEntrySummary[];
}
