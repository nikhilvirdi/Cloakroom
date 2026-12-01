import { AlertCircle, Clock, WifiOff } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { formatUtcTime } from '@/lib/format';
import type { DemoScenario } from '@/types';

export interface StateBannerProps {
  readonly scenario: DemoScenario;
  readonly lastSyncAt: string | null;
  readonly errorMessage: string | null;
  readonly onResetScenario: () => void;
}

export function StateBanner({
  scenario,
  lastSyncAt,
  errorMessage,
  onResetScenario,
}: StateBannerProps) {
  if (scenario === 'nominal' || scenario === 'loading' || scenario === 'empty') {
    return null;
  }

  if (scenario === 'disconnected') {
    return (
      <div
        role="alert"
        className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--status-danger-border)] bg-[var(--status-danger-bg)] px-3.5 py-2 text-xs"
      >
        <div className="flex min-w-0 items-center gap-2.5">
          <WifiOff className="h-3.5 w-3.5 shrink-0 text-danger" />
          <div className="min-w-0">
            <span className="font-medium text-danger">Kernel telemetry disconnected. </span>
            <span className="text-text-secondary">
              {errorMessage ?? 'Loopback CloakKernel socket is unreachable.'}
            </span>
          </div>
        </div>
        <Button variant="secondary" size="xs" onClick={onResetScenario}>
          Restore demo feed
        </Button>
      </div>
    );
  }

  if (scenario === 'stale') {
    return (
      <div
        role="status"
        className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--status-pending-border)] bg-[var(--status-pending-bg)] px-3.5 py-2 text-xs"
      >
        <div className="flex min-w-0 items-center gap-2.5">
          <Clock className="h-3.5 w-3.5 shrink-0 text-pending" />
          <div className="min-w-0">
            <span className="font-medium text-pending">Stale telemetry snapshot. </span>
            <span className="text-text-secondary">
              Last synchronized {lastSyncAt ? formatUtcTime(lastSyncAt) : 'unknown'}; live SSE
              heartbeat delayed.
            </span>
          </div>
        </div>
        <Button variant="secondary" size="xs" onClick={onResetScenario}>
          Resume demo stream
        </Button>
      </div>
    );
  }

  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-3 rounded-[var(--radius-lg)] border border-[var(--status-danger-border)] bg-[var(--status-danger-bg)] px-3.5 py-2 text-xs"
    >
      <div className="flex min-w-0 items-center gap-2.5">
        <AlertCircle className="h-3.5 w-3.5 shrink-0 text-danger" />
        <div className="min-w-0">
          <span className="font-medium text-danger">Telemetry integrity fault. </span>
          <span className="text-text-secondary">{errorMessage}</span>
        </div>
      </div>
      <Button variant="secondary" size="xs" onClick={onResetScenario}>
        Reset fault state
      </Button>
    </div>
  );
}
