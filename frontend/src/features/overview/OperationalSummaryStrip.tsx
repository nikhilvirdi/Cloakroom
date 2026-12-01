import { Activity, ClockAlert, RotateCcw, ShieldBan } from 'lucide-react';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/cn';
import { formatCount } from '@/lib/format';
import type { OperationalMetrics, TimeRangeKey } from '@/types';

export interface OperationalSummaryStripProps {
  readonly metrics: OperationalMetrics;
  readonly timeRange: TimeRangeKey;
  readonly loading: boolean;
  readonly disconnected: boolean;
}

export function OperationalSummaryStrip({
  metrics,
  timeRange,
  loading,
  disconnected,
}: OperationalSummaryStripProps) {
  const hasPending = metrics.pendingApprovals > 0 && !disconnected;

  const cells = [
    {
      id: 'calls',
      label: 'Total tool calls',
      value: disconnected ? '—' : formatCount(metrics.totalToolCalls),
      context: disconnected
        ? 'Kernel telemetry disconnected'
        : `${metrics.connectedServersCount} servers · window ${timeRange}`,
      icon: Activity,
      emphasized: false,
      valueTone: 'text-text-primary',
    },
    {
      id: 'blocked',
      label: 'Blocked tool calls',
      value: disconnected ? '—' : formatCount(metrics.blockedToolCalls),
      context: disconnected ? 'No policy counts available' : metrics.policyTriggerSummary,
      icon: ShieldBan,
      emphasized: false,
      valueTone:
        metrics.blockedToolCalls > 0 && !disconnected ? 'text-danger' : 'text-text-primary',
    },
    {
      id: 'pending',
      label: 'Pending approvals',
      value: disconnected ? '—' : formatCount(metrics.pendingApprovals),
      context: disconnected
        ? 'Approval queue unreachable'
        : hasPending
          ? 'Human review required before dispatch'
          : 'Authorization queue clear',
      icon: ClockAlert,
      emphasized: hasPending,
      valueTone: hasPending ? 'text-pending' : 'text-text-primary',
    },
    {
      id: 'undoable',
      label: 'Undoable transactions',
      value: disconnected ? '—' : formatCount(metrics.undoableTransactions),
      context: disconnected ? 'WAL ledger unavailable' : 'Snapshot-verified R2 operations',
      icon: RotateCcw,
      emphasized: false,
      valueTone: 'text-text-primary',
    },
  ] as const;

  return (
    <section aria-label="Operational summary">
      <div className="grid grid-cols-1 gap-px overflow-hidden rounded-[var(--radius-lg)] border border-border-default bg-border-default sm:grid-cols-2 xl:grid-cols-4">
        {cells.map((cell) => {
          const Icon = cell.icon;
          return (
            <div
              key={cell.id}
              className={cn(
                'relative flex flex-col justify-between gap-2 bg-surface px-4 py-3',
                cell.emphasized && 'bg-[var(--status-pending-bg)]',
              )}
            >
              {cell.emphasized ? (
                <span
                  aria-hidden
                  className="absolute inset-y-0 left-0 w-0.5 bg-[var(--status-pending-dot)]"
                />
              ) : null}

              <div className="flex items-center justify-between gap-2">
                <span className="text-xs font-medium text-text-secondary">{cell.label}</span>
                <Icon
                  className={cn(
                    'h-3.5 w-3.5 shrink-0',
                    cell.emphasized ? 'text-pending' : 'text-text-muted',
                  )}
                  strokeWidth={1.75}
                />
              </div>

              {loading ? (
                <div className="space-y-1.5 py-0.5">
                  <Skeleton className="h-6 w-16" />
                  <Skeleton className="h-3.5 w-40" />
                </div>
              ) : (
                <>
                  <div
                    className={cn(
                      'font-mono text-xl font-semibold tracking-tight tabular-nums',
                      cell.valueTone,
                    )}
                  >
                    {cell.value}
                  </div>
                  <p className="truncate font-mono text-[11px] text-text-muted">{cell.context}</p>
                </>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
