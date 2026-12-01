import { APP_VERSION } from '@/config/navigation';
import type { DemoScenario, OverviewResponse, SystemHealthRecord, TimeRangeKey } from '@/types';
import {
  FIXTURE_METRICS_BY_RANGE,
  FIXTURE_PENDING_APPROVALS,
  FIXTURE_RECENT_ACTIVITY,
  FIXTURE_SECURITY_OVERVIEW,
  FIXTURE_SERIES_BY_RANGE,
  FIXTURE_SYNC_TIMESTAMP,
  FIXTURE_SYSTEM_HEALTH,
  FIXTURE_TRANSACTIONS,
  STALE_SYNC_TIMESTAMP,
} from './fixtures/overviewFixtures';

/**
 * Isolated Control Room data boundary.
 *
 * Replace this fixture adapter with real loopback HTTP + SSE clients when the
 * FastAPI Control Room endpoints are connected, preserving UI contracts untouched.
 */
export function getOverviewSnapshot(
  timeRange: TimeRangeKey,
  scenario: DemoScenario = 'nominal',
): OverviewResponse {
  if (scenario === 'empty') {
    return {
      isDemoFixture: true,
      scenario,
      appVersion: APP_VERSION,
      timeRange,
      kernelConnection: 'simulated',
      lastSyncAt: FIXTURE_SYNC_TIMESTAMP,
      errorMessage: null,
      metrics: {
        totalToolCalls: 0,
        blockedToolCalls: 0,
        pendingApprovals: 0,
        undoableTransactions: 0,
        connectedServersCount: 0,
        policyTriggerSummary: 'No tool traffic recorded',
      },
      activitySeries: FIXTURE_SERIES_BY_RANGE[timeRange].map((b) => ({
        ...b,
        successful: 0,
        blocked: 0,
        failed: 0,
        pending: 0,
      })),
      pendingApprovals: [],
      recentActivity: [],
      securityOverview: {
        protectedIdentifiersCount: 0,
        activeTaintedSessions: 0,
        blockedSensitiveTransfers: 0,
        quarantinedToolsOrServers: 0,
        outstandingAlertsCount: 0,
        alerts: [],
      },
      recentTransactions: [],
      systemHealth: FIXTURE_SYSTEM_HEALTH.map((item): SystemHealthRecord => ({
        ...item,
        status: item.id === 'health_kernel' ? 'healthy' : 'unknown',
        summary:
          item.id === 'health_kernel'
            ? 'Kernel idle; awaiting MCP host connections'
            : 'No session telemetry emitted yet',
        metric: '—',
        lastTelemetryAt: item.id === 'health_kernel' ? FIXTURE_SYNC_TIMESTAMP : null,
      })),
    };
  }

  if (scenario === 'disconnected') {
    return {
      isDemoFixture: true,
      scenario,
      appVersion: APP_VERSION,
      timeRange,
      kernelConnection: 'disconnected',
      lastSyncAt: STALE_SYNC_TIMESTAMP,
      errorMessage: 'Control Room SSE stream disconnected from loopback daemon (127.0.0.1:8787).',
      metrics: {
        totalToolCalls: 0,
        blockedToolCalls: 0,
        pendingApprovals: 0,
        undoableTransactions: 0,
        connectedServersCount: 0,
        policyTriggerSummary: 'Telemetry unavailable',
      },
      activitySeries: [],
      pendingApprovals: [],
      recentActivity: [],
      securityOverview: {
        protectedIdentifiersCount: 0,
        activeTaintedSessions: 0,
        blockedSensitiveTransfers: 0,
        quarantinedToolsOrServers: 0,
        outstandingAlertsCount: 0,
        alerts: [],
      },
      recentTransactions: [],
      systemHealth: FIXTURE_SYSTEM_HEALTH.map((item): SystemHealthRecord => ({
        ...item,
        status: item.id === 'health_kernel' ? 'unavailable' : 'unknown',
        summary:
          item.id === 'health_kernel'
            ? 'No response from loopback CloakKernel socket'
            : 'Telemetry unreachable while daemon is offline',
        metric: 'No signal',
        lastTelemetryAt: null,
      })),
    };
  }

  if (scenario === 'error') {
    return {
      isDemoFixture: true,
      scenario,
      appVersion: APP_VERSION,
      timeRange,
      kernelConnection: 'degraded',
      lastSyncAt: STALE_SYNC_TIMESTAMP,
      errorMessage:
        'Overview snapshot query failed: integrity check could not validate ledger checkpoint.',
      metrics: FIXTURE_METRICS_BY_RANGE[timeRange],
      activitySeries: FIXTURE_SERIES_BY_RANGE[timeRange],
      pendingApprovals: FIXTURE_PENDING_APPROVALS,
      recentActivity: FIXTURE_RECENT_ACTIVITY,
      securityOverview: FIXTURE_SECURITY_OVERVIEW,
      recentTransactions: FIXTURE_TRANSACTIONS,
      systemHealth: FIXTURE_SYSTEM_HEALTH.map((item) =>
        item.id === 'health_ledger'
          ? {
              ...item,
              status: 'degraded',
              summary: 'Checkpoint verification error reported in simulated fault state',
            }
          : item,
      ),
    };
  }

  const isStale = scenario === 'stale';

  return {
    isDemoFixture: true,
    scenario,
    appVersion: APP_VERSION,
    timeRange,
    kernelConnection: scenario === 'loading' ? 'syncing' : isStale ? 'degraded' : 'simulated',
    lastSyncAt: isStale ? STALE_SYNC_TIMESTAMP : FIXTURE_SYNC_TIMESTAMP,
    errorMessage: null,
    metrics: FIXTURE_METRICS_BY_RANGE[timeRange],
    activitySeries: FIXTURE_SERIES_BY_RANGE[timeRange],
    pendingApprovals: FIXTURE_PENDING_APPROVALS,
    recentActivity: FIXTURE_RECENT_ACTIVITY,
    securityOverview: FIXTURE_SECURITY_OVERVIEW,
    recentTransactions: FIXTURE_TRANSACTIONS,
    systemHealth: FIXTURE_SYSTEM_HEALTH,
  };
}
