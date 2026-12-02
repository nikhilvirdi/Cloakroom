import { createContext, useContext } from 'react';
import type { ControlRoomClient } from './api';

export type AuthState = 'checking' | 'locked' | 'ready' | 'expired' | 'unavailable';
export type StreamState = 'connecting' | 'live' | 'reconnecting';

export interface ControlRoomConnection {
  client: ControlRoomClient;
  auth: AuthState;
  stream: StreamState;
  revision: number;
}

export const ControlRoomContext = createContext<ControlRoomConnection | null>(null);

export function useControlRoom() {
  const connection = useContext(ControlRoomContext);
  if (!connection) throw new Error('Control Room layout is required');
  return connection;
}
