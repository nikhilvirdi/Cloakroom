import type { TimelineEntry, WalStatus } from './api';

export const STATES: Record<WalStatus, { label: string; checkpoint: number; detail: string }> = {
  RESERVED: { label: 'Reserved', checkpoint: 0, detail: 'The request has a ledger reservation.' },
  AWAITING_APPROVAL: {
    label: 'Awaiting approval',
    checkpoint: 1,
    detail: 'The kernel paused this request for operator authorization.',
  },
  APPROVED: {
    label: 'Approved',
    checkpoint: 1,
    detail: 'Operator authorization is recorded. Dispatch is still unconfirmed.',
  },
  DISPATCHED: {
    label: 'Dispatched',
    checkpoint: 2,
    detail: 'The ledger recorded dispatch intent. A downstream result is still unconfirmed.',
  },
  COMMITTED: {
    label: 'Committed',
    checkpoint: 3,
    detail: 'The kernel recorded a committed outcome.',
  },
  UNCERTAIN: {
    label: 'Uncertain',
    checkpoint: 3,
    detail: 'The kernel could not verify the outcome.',
  },
  FAILED: { label: 'Failed', checkpoint: 3, detail: 'The ledger recorded a failed outcome.' },
  COMPENSATED: {
    label: 'Compensated',
    checkpoint: 4,
    detail: 'The ledger recorded verified compensation.',
  },
  COMPENSATION_CONFLICT: {
    label: 'Recovery conflict',
    checkpoint: 4,
    detail: 'The ledger recorded a recovery conflict.',
  },
  COMPENSATION_FAILED: {
    label: 'Recovery failed',
    checkpoint: 4,
    detail: 'The ledger recorded a failed recovery.',
  },
  DENIED: {
    label: 'Denied',
    checkpoint: 1,
    detail: 'The request stopped before dispatch. The ledger view does not expose the cause.',
  },
};

export const CHECKPOINTS = ['Journal', 'Before dispatch', 'Dispatch', 'Outcome', 'Recovery'];

export function formatCode(value: string) {
  return value.toLowerCase().replaceAll('_', ' ');
}

export function statusLabel(status: WalStatus) {
  return STATES[status].label;
}

export function sinkLabel(sink: TimelineEntry['sink']) {
  return formatCode(sink);
}
