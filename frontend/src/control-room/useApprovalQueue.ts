import { useEffect, useRef, useState } from 'react';
import type { ApprovalBinding, PendingApproval } from './api';
import { useControlRoom } from './connection';

export type QueueRecord = {
  approval: PendingApproval;
  pending: boolean;
  submitted?: boolean;
};

const EMPTY = {
  records: [] as QueueRecord[],
  fresh: new Set<string>(),
  checked: false,
  stale: false,
  at: 0,
};

export function useApprovalQueue() {
  const { auth, client, revision } = useControlRoom();
  const [queue, setQueue] = useState(EMPTY);
  const refreshRef = useRef<() => void>(null);

  useEffect(() => {
    if (auth !== 'ready') return;
    const controller = new AbortController();
    let inFlight = false;
    let queued = false;
    const refresh = async () => {
      if (controller.signal.aborted || document.hidden) return;
      if (inFlight) {
        queued = true;
        return;
      }
      inFlight = true;
      try {
        const cards = await client.pendingApprovals(
          AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]),
        );
        if (controller.signal.aborted) return;
        const at = Date.now();
        setQueue((previous) => {
          const known = new Map(previous.records.map((row) => [row.approval.id, row]));
          const incoming = cards.map((approval): QueueRecord => {
            const old = known.get(approval.id);
            return old?.submitted !== undefined ? old : { approval, pending: true };
          });
          const ids = new Set(cards.map((card) => card.id));
          const closed = previous.records
            .filter((row) => !ids.has(row.approval.id))
            .map((row) => (row.pending ? { ...row, pending: false } : row));
          return {
            records: [
              ...incoming.filter((row) => row.pending),
              ...incoming
                .filter((row) => !row.pending)
                .concat(closed)
                .slice(0, 50),
            ],
            checked: true,
            stale: false,
            at,
            fresh: new Set(
              previous.checked
                ? cards.filter((card) => !known.has(card.id)).map((card) => card.id)
                : [],
            ),
          };
        });
      } catch {
        if (!controller.signal.aborted) setQueue((previous) => ({ ...previous, stale: true }));
      } finally {
        inFlight = false;
        if (queued && !controller.signal.aborted) {
          queued = false;
          void refresh();
        }
      }
    };

    const sync = () => void refresh();
    refreshRef.current = sync;
    const interval = window.setInterval(sync, 4000);
    document.addEventListener('visibilitychange', sync);
    return () => {
      controller.abort();
      refreshRef.current = null;
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [auth, client]);

  useEffect(() => refreshRef.current?.(), [revision]);

  const nextExpiry = queue.records.reduce((next, row) => {
    const expires = Date.parse(row.approval.expiresAt);
    return row.pending && expires > queue.at ? Math.min(next, expires) : next;
  }, Infinity);

  useEffect(() => {
    if (!Number.isFinite(nextExpiry)) return;
    const timer = window.setTimeout(
      () => {
        setQueue((previous) => ({ ...previous, at: Date.now() }));
        refreshRef.current?.();
      },
      Math.max(0, nextExpiry - Date.now()) + 1,
    );
    return () => window.clearTimeout(timer);
  }, [nextExpiry]);

  function recordDecision(bindings: readonly ApprovalBinding[], approved: boolean) {
    const ids = new Set(bindings.map((binding) => binding.id));
    setQueue((previous) => ({
      ...previous,
      records: previous.records.map((row) =>
        ids.has(row.approval.id) ? { ...row, pending: false, submitted: approved } : row,
      ),
    }));
  }

  return { ...queue, refresh: () => refreshRef.current?.(), recordDecision };
}

export function queueLabel(record: QueueRecord, now: number) {
  if (record.submitted !== undefined)
    return record.submitted ? 'Approval submitted' : 'Denial submitted';
  if (!record.pending) return 'No longer pending';
  return Date.parse(record.approval.expiresAt) > now ? 'Awaiting authorization' : 'Window ended';
}
