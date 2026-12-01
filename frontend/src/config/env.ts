import type { DataSourceMode } from '@/types';

export interface FrontendConfig {
  readonly dataSource: DataSourceMode;
  readonly apiBaseUrl: string;
  readonly ssePath: string;
  readonly requestTimeoutMs: number;
  readonly appEnv: 'development' | 'staging' | 'production';
}

const DEFAULT_TIMEOUT_MS = 10_000;
const MIN_TIMEOUT_MS = 1_000;
const MAX_TIMEOUT_MS = 60_000;

function parseDataSource(raw: string | undefined): DataSourceMode {
  return raw === 'live' ? 'live' : 'mock';
}

function parseAppEnv(raw: string | undefined): FrontendConfig['appEnv'] {
  if (raw === 'staging' || raw === 'production') {
    return raw;
  }
  return 'development';
}

function normalizeBasePath(raw: string | undefined, fallback: string): string {
  const trimmed = raw?.trim();
  if (!trimmed) {
    return fallback;
  }
  return trimmed.endsWith('/') && trimmed.length > 1 ? trimmed.slice(0, -1) : trimmed;
}

function normalizeSubPath(raw: string | undefined, fallback: string): string {
  const trimmed = raw?.trim();
  if (!trimmed) {
    return fallback;
  }
  return trimmed.startsWith('/') ? trimmed : `/${trimmed}`;
}

function parseTimeoutMs(raw: string | undefined): number {
  if (!raw) {
    return DEFAULT_TIMEOUT_MS;
  }
  const parsed = Number.parseInt(raw, 10);
  if (!Number.isFinite(parsed)) {
    return DEFAULT_TIMEOUT_MS;
  }
  return Math.min(Math.max(parsed, MIN_TIMEOUT_MS), MAX_TIMEOUT_MS);
}

export const env: FrontendConfig = {
  dataSource: parseDataSource(import.meta.env.VITE_DATA_SOURCE),
  apiBaseUrl: normalizeBasePath(import.meta.env.VITE_API_BASE_URL, '/api'),
  ssePath: normalizeSubPath(import.meta.env.VITE_SSE_PATH, '/events'),
  requestTimeoutMs: parseTimeoutMs(import.meta.env.VITE_REQUEST_TIMEOUT_MS),
  appEnv: parseAppEnv(import.meta.env.VITE_APP_ENV),
};
