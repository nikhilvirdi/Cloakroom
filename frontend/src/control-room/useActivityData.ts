import { useEffect, useRef, useState } from 'react';
import type { TaintView, TimelineEntry } from './api';
import { useControlRoom } from './connection';

const EMPTY = {
  entries: null as TimelineEntry[] | null,
  taint: null as TaintView | null,
  ledgerStale: false,
  taintStale: false,
  updated: null as Date | null,
  fresh: new Set<string>(),
};

export function useActivityData(limit: number) {
  const { auth, client, revision } = useControlRoom();
  const [data, setData] = useState(EMPTY);
  const invalidate = useRef<() => void>(null);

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
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]);
      const [ledger, taint] = await Promise.allSettled([
        client.timeline(limit, signal),
        client.taint(signal),
      ]);
      if (controller.signal.aborted) return;
      const updated = new Date();
      setData((previous) => {
        const latest = ledger.status === 'fulfilled' ? ledger.value : previous.entries;
        return {
          entries: latest,
          taint: taint.status === 'fulfilled' ? taint.value : previous.taint,
          ledgerStale: ledger.status === 'rejected',
          taintStale: taint.status === 'rejected',
          updated: ledger.status === 'fulfilled' ? updated : previous.updated,
          fresh: new Set(
            previous.entries && ledger.status === 'fulfilled'
              ? ledger.value
                  .filter((entry) => entry.seq > (previous.entries?.[0]?.seq ?? 0))
                  .map((entry) => entry.id)
              : [],
          ),
        };
      });
      inFlight = false;
      if (queued) {
        queued = false;
        void refresh();
      }
    };

    const sync = () => void refresh();
    invalidate.current = sync;
    // The kernel does not send a timeline hint for ordinary tool calls.
    const interval = window.setInterval(sync, 4000);
    document.addEventListener('visibilitychange', sync);
    return () => {
      invalidate.current = null;
      controller.abort();
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [auth, client, limit]);

  useEffect(() => {
    invalidate.current?.();
  }, [auth, client, limit, revision]);

  return { ...data, refresh: () => invalidate.current?.() };
}
