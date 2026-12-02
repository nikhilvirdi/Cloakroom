import { useEffect, useState } from 'react';
import { ControlRoomClient, ControlRoomError, EVENTS, isLocalControlRoomOrigin } from './api';
import type { AuthState, StreamState } from './connection';

export function useConnection() {
  const [auth, setAuth] = useState<AuthState>('checking');
  const [stream, setStream] = useState<StreamState>('connecting');
  const [revision, setRevision] = useState(0);
  const [client] = useState(() => new ControlRoomClient(() => setAuth('expired')));

  useEffect(() => {
    if (auth !== 'checking') return;
    if (!isLocalControlRoomOrigin()) {
      const timer = window.setTimeout(() => setAuth('unavailable'));
      return () => window.clearTimeout(timer);
    }

    const request = new AbortController();
    void client.authenticate(AbortSignal.any([request.signal, AbortSignal.timeout(6000)])).then(
      () => {
        if (!request.signal.aborted) setAuth('ready');
      },
      (error: unknown) => {
        if (request.signal.aborted) return;
        setAuth(
          error instanceof ControlRoomError && error.status === 401 ? 'locked' : 'unavailable',
        );
      },
    );
    return () => request.abort();
  }, [auth, client]);

  useEffect(() => {
    if (auth !== 'ready') return;
    let source: EventSource | null = null;
    let refresh: number | undefined;
    let reconnect: number | undefined;
    let delay = 800;
    const invalidate = () => {
      if (refresh !== undefined) return;
      refresh = window.setTimeout(() => {
        refresh = undefined;
        setRevision((value) => value + 1);
      }, 120);
    };

    const connect = () => {
      if (source || document.hidden) return;
      window.clearTimeout(reconnect);
      const opening = new EventSource('/api/events');
      source = opening;
      opening.onopen = () => {
        delay = 800;
        setStream('live');
        invalidate();
      };
      opening.onerror = () => {
        opening.close();
        source = null;
        setStream('reconnecting');
        invalidate();
        reconnect = window.setTimeout(connect, delay);
        delay = Math.min(delay * 2, 12000);
      };
      for (const type of EVENTS) opening.addEventListener(type, invalidate);
    };

    connect();
    document.addEventListener('visibilitychange', connect);
    return () => {
      source?.close();
      window.clearTimeout(refresh);
      window.clearTimeout(reconnect);
      document.removeEventListener('visibilitychange', connect);
    };
  }, [auth]);

  const unlock = async (secret: string, signal: AbortSignal) => {
    await client.authenticate(AbortSignal.any([signal, AbortSignal.timeout(6000)]), secret);
    if (signal.aborted) return;
    setStream('connecting');
    setAuth('ready');
  };

  const signOut = async (signal: AbortSignal) => {
    await client.logout(AbortSignal.any([signal, AbortSignal.timeout(6000)]));
    if (!signal.aborted) setAuth('locked');
  };

  return { auth, stream, revision, client, unlock, signOut, retry: () => setAuth('checking') };
}
