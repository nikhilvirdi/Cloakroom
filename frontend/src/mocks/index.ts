import { env } from '@/config/env';
import type { ControlRoomSnapshot } from '@/types';
import { MOCK_APPROVALS } from './approvals';
import { MOCK_WAL_ENTRIES } from './auditLog';
import { MOCK_LIVE_EVENTS } from './liveTraffic';
import { MOCK_CATALOG_TOOLS, MOCK_SYSTEM_STATUS } from './system';
import { MOCK_VAULT_POLICY } from './vaultPolicy';

/**
 * Isolated read boundary for Control Room state.
 * Currently backed by synthetic domain mocks; route-by-route pages will
 * switch cleanly to live HTTP/SSE clients when backend endpoints are wired.
 */
export function getControlRoomSnapshot(): ControlRoomSnapshot {
  return {
    dataSource: env.dataSource,
    system: MOCK_SYSTEM_STATUS,
    liveEvents: MOCK_LIVE_EVENTS,
    approvals: MOCK_APPROVALS,
    vaultPolicy: MOCK_VAULT_POLICY,
    catalogTools: MOCK_CATALOG_TOOLS,
    walEntries: MOCK_WAL_ENTRIES,
  };
}

export {
  MOCK_APPROVALS,
  MOCK_CATALOG_TOOLS,
  MOCK_LIVE_EVENTS,
  MOCK_SYSTEM_STATUS,
  MOCK_VAULT_POLICY,
  MOCK_WAL_ENTRIES,
};
