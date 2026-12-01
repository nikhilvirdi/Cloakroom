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

export type DataSourceMode = 'mock' | 'live';

export type TimeRangeKey = '1h' | '24h' | '7d' | '30d';

export type DemoScenario = 'nominal' | 'loading' | 'empty' | 'disconnected' | 'stale' | 'error';

export type KernelConnectionStatus = 'simulated' | 'disconnected' | 'degraded' | 'syncing';

export type InfraHealthStatus = 'healthy' | 'degraded' | 'unavailable' | 'unknown';

export type ExecutionOutcome = 'success' | 'blocked' | 'failed' | 'pending';

export type TransactionOutcome = 'committed' | 'failed' | 'uncertain' | 'restored' | 'compensated';

export type ApprovalRiskLevel = 'critical' | 'high' | 'medium' | 'low';

export type ReversibilityClass = 'R0' | 'R1' | 'R2' | 'R3' | 'R4';

export type SinkClass = 'LOCAL_CLOSED' | 'LOCAL_DEVICE' | 'OPEN_WORLD' | 'EXTERNAL_RECIPIENT';

export interface OperationalMetrics {
  readonly totalToolCalls: number;
  readonly blockedToolCalls: number;
  readonly pendingApprovals: number;
  readonly undoableTransactions: number;
  readonly connectedServersCount: number;
  readonly policyTriggerSummary: string;
}

export interface ActivityTimeBucket {
  readonly label: string;
  readonly isoTimestamp: string;
  readonly successful: number;
  readonly blocked: number;
  readonly failed: number;
  readonly pending: number;
}

export interface PendingApprovalRecord {
  readonly id: string;
  readonly walEntryId: string;
  readonly toolName: string;
  readonly agentLabel: string;
  readonly sessionId: string;
  readonly targetServer: string;
  readonly reversibility: ReversibilityClass;
  readonly sink: SinkClass;
  readonly riskLevel: ApprovalRiskLevel;
  readonly requestedAt: string;
  readonly expiresAt: string;
  readonly expiresInSeconds: number;
  readonly payloadSha256: string;
  readonly cloakedPayloadPreview: string;
  readonly destinationNote: string;
  readonly destinationFlags: readonly string[];
  readonly taintLineage: readonly string[];
  readonly policyRule: string;
}

export interface ExecutionRecord {
  readonly id: string;
  readonly status: ExecutionOutcome;
  readonly toolName: string;
  readonly serverId: string;
  readonly sessionId: string;
  readonly timestamp: string;
  readonly durationMs: number;
  readonly reversibility: ReversibilityClass;
  readonly sink: SinkClass;
  readonly policyAction: 'ALLOW' | 'REQUIRE_APPROVAL' | 'HARD_DENY';
  readonly reasonCode: string;
  readonly maskedEntitiesCount: number;
  readonly walEntryId: string;
  readonly cloakedArgsPreview: string;
  readonly cloakedResultPreview: string;
}

export interface SecurityAlertItem {
  readonly id: string;
  readonly severity: 'high' | 'medium' | 'low';
  readonly title: string;
  readonly target: string;
  readonly detectedAt: string;
}

export interface SecurityOverviewData {
  readonly protectedIdentifiersCount: number;
  readonly activeTaintedSessions: number;
  readonly blockedSensitiveTransfers: number;
  readonly quarantinedToolsOrServers: number;
  readonly outstandingAlertsCount: number;
  readonly alerts: readonly SecurityAlertItem[];
}

export interface TransactionRecord {
  readonly id: string;
  readonly txId: string;
  readonly seqNo: number;
  readonly toolName: string;
  readonly serverId: string;
  readonly sessionId: string;
  readonly reversibility: ReversibilityClass;
  readonly status: TransactionOutcome;
  readonly timestamp: string;
  readonly undoAvailable: boolean;
  readonly undoEligibilityLabel: string;
  readonly undoReason: string;
  readonly preSnapshotChecksum: string | null;
  readonly postSnapshotChecksum: string | null;
  readonly prevHash: string;
  readonly entryHash: string;
  readonly payloadSha256: string;
}

export interface SystemHealthRecord {
  readonly id: string;
  readonly component: string;
  readonly status: InfraHealthStatus;
  readonly summary: string;
  readonly metric: string;
  readonly lastTelemetryAt: string | null;
}

export interface OverviewResponse {
  readonly isDemoFixture: true;
  readonly scenario: DemoScenario;
  readonly appVersion: string;
  readonly timeRange: TimeRangeKey;
  readonly kernelConnection: KernelConnectionStatus;
  readonly lastSyncAt: string | null;
  readonly errorMessage: string | null;
  readonly metrics: OperationalMetrics;
  readonly activitySeries: readonly ActivityTimeBucket[];
  readonly pendingApprovals: readonly PendingApprovalRecord[];
  readonly recentActivity: readonly ExecutionRecord[];
  readonly securityOverview: SecurityOverviewData;
  readonly recentTransactions: readonly TransactionRecord[];
  readonly systemHealth: readonly SystemHealthRecord[];
}
