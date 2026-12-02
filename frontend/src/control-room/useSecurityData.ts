import { useEffect, useRef, useState } from 'react';
import type { PendingApproval, PinDrift, PinsView, TaintView, TimelineEntry } from './api';
import { useControlRoom } from './connection';

export const SECURITY_LEDGER_LIMIT = 50;

type Resource<T> = { value?: T; stale: boolean };

type Snapshot = {
  taint: Resource<TaintView>;
  pins: Resource<PinsView>;
  ledger: Resource<TimelineEntry[]>;
  approvals: Resource<PendingApproval[]>;
  changes: ReadonlyMap<string, number>;
};

const EMPTY: Snapshot = {
  taint: { stale: false },
  pins: { stale: false },
  ledger: { stale: false },
  approvals: { stale: false },
  changes: new Map(),
};

export function pinKey(drift: PinDrift) {
  return JSON.stringify([drift.server, drift.tool]);
}

export function sourceKey(session: string, source: string) {
  return JSON.stringify([session, source]);
}

function resource<T>(previous: Resource<T>, result: PromiseSettledResult<T>): Resource<T> {
  return result.status === 'fulfilled'
    ? { value: result.value, stale: false }
    : { ...previous, stale: true };
}

function recordChanges(
  previous: Snapshot,
  taint: TaintView | undefined,
  pins: PinsView | undefined,
) {
  const changes = new Map<string, number>();
  const mark = (key: string, changed: boolean) => {
    const version = (previous.changes.get(key) ?? 0) + Number(changed);
    if (version) changes.set(key, version);
  };
  const previousSessions = previous.taint.value?.sessions;
  for (const session of taint?.sessions ?? []) {
    const old = previousSessions?.find((item) => item.id === session.id);
    const sources = new Map(old?.sources.map((source) => [source.id, source]));
    const untrusted = (items: typeof session.sources) =>
      items.some((source) => source.integrity === 'UNTRUSTED' && !source.dismissed);
    mark(`session:${session.id}`, !!old && untrusted(old.sources) !== untrusted(session.sources));
    for (const source of session.sources) {
      const earlier = sources.get(source.id);
      mark(
        `source:${sourceKey(session.id, source.id)}`,
        !!previous.taint.value?.connected &&
          (!earlier ||
            earlier.dismissed !== source.dismissed ||
            earlier.integrity !== source.integrity),
      );
    }
  }
  const previousDrifts = new Map(
    previous.pins.value?.drifts.map((drift) => [pinKey(drift), drift]),
  );
  for (const drift of pins?.drifts ?? []) {
    const key = pinKey(drift);
    const old = previousDrifts.get(key);
    mark(`pin:${key}`, !!previous.pins.value?.connected && old?.status !== drift.status);
  }
  return changes;
}

export function useSecurityData() {
  const { auth, client, revision } = useControlRoom();
  const [snapshot, setSnapshot] = useState(EMPTY);
  const refreshRef = useRef<((afterWrite?: boolean) => void) | null>(null);

  useEffect(() => {
    if (auth !== 'ready') return;
    const controller = new AbortController();
    let inFlight = false;
    let queued = false;
    let generation = 0;
    const refresh = async () => {
      if (controller.signal.aborted || document.hidden) return;
      if (inFlight) {
        queued = true;
        return;
      }
      inFlight = true;
      const startedAt = generation;
      const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]);
      const [taint, pins, ledger, approvals] = await Promise.allSettled([
        client.taint(signal),
        client.pins(signal),
        client.timeline(SECURITY_LEDGER_LIMIT, signal),
        client.pendingApprovals(signal),
      ] as const);
      if (!controller.signal.aborted && generation === startedAt) {
        setSnapshot((old) => {
          const nextTaint = resource(old.taint, taint);
          const nextPins = resource(old.pins, pins);
          return {
            taint: nextTaint,
            pins: nextPins,
            ledger: resource(old.ledger, ledger),
            approvals: resource(old.approvals, approvals),
            changes: recordChanges(old, nextTaint.value, nextPins.value),
          };
        });
      }
      inFlight = false;
      if (queued) {
        queued = false;
        void refresh();
      }
    };

    const sync = () => void refresh();
    refreshRef.current = (afterWrite) => {
      if (afterWrite) {
        generation += 1;
        setSnapshot((previous) => ({
          ...previous,
          taint: { ...previous.taint, stale: true },
          pins: { ...previous.pins, stale: true },
        }));
      }
      sync();
    };
    const timer = window.setInterval(sync, 4000);
    document.addEventListener('visibilitychange', sync);
    return () => {
      controller.abort();
      refreshRef.current = null;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', sync);
    };
  }, [auth, client]);

  useEffect(() => refreshRef.current?.(), [revision]);

  return { ...snapshot, refresh: (afterWrite?: boolean) => refreshRef.current?.(afterWrite) };
}
