import { useEffect, useRef, useState } from 'react';
import type { MetricsView } from './api';
import { useControlRoom } from './connection';

export function useMetrics() {
  const { auth, client } = useControlRoom();
  const [data, setData] = useState<{
    metrics: MetricsView | null;
    stale: boolean;
    updated: Date | null;
  }>({ metrics: null, stale: false, updated: null });
  const refreshNow = useRef<() => void>(null);

  useEffect(() => {
    if (auth !== 'ready') return;
    const controller = new AbortController();
    let inFlight = false;
    const refresh = async () => {
      if (controller.signal.aborted || document.hidden || inFlight) return;
      inFlight = true;
      try {
        const metrics = await client.metrics(
          AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]),
        );
        if (!controller.signal.aborted) setData({ metrics, stale: false, updated: new Date() });
      } catch {
        if (!controller.signal.aborted) setData((previous) => ({ ...previous, stale: true }));
      } finally {
        inFlight = false;
      }
    };
    const sync = () => void refresh();
    refreshNow.current = sync;
    sync();
    const interval = window.setInterval(sync, 2000);
    document.addEventListener('visibilitychange', sync);
    return () => {
      refreshNow.current = null;
      controller.abort();
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [auth, client]);

  return { ...data, refresh: () => refreshNow.current?.() };
}
