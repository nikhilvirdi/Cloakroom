import { BellRing, Menu } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/cn';
import { formatUtcShort, formatUtcTime } from '@/lib/format';
import type { DemoScenario, KernelConnectionStatus, TimeRangeKey } from '@/types';

const TIME_RANGES: readonly TimeRangeKey[] = ['1h', '24h', '7d', '30d'];

const SCENARIO_OPTIONS: readonly { readonly value: DemoScenario; readonly label: string }[] = [
  { value: 'nominal', label: 'Fixture: Nominal' },
  { value: 'loading', label: 'Fixture: Loading' },
  { value: 'empty', label: 'Fixture: Empty' },
  { value: 'stale', label: 'Fixture: Stale' },
  { value: 'disconnected', label: 'Fixture: Offline' },
  { value: 'error', label: 'Fixture: Error' },
];

export interface TopHeaderProps {
  readonly pageTitle: string;
  readonly kernelConnection: KernelConnectionStatus;
  readonly timeRange: TimeRangeKey;
  readonly onChangeTimeRange: (range: TimeRangeKey) => void;
  readonly scenario: DemoScenario;
  readonly onChangeScenario: (scenario: DemoScenario) => void;
  readonly lastSyncAt: string | null;
  readonly pendingApprovalsCount: number;
  readonly onOpenPendingShortcut: () => void;
  readonly onOpenMobileNav: () => void;
}

function connectionMeta(status: KernelConnectionStatus): {
  readonly label: string;
  readonly dot: string;
  readonly hint: string;
} {
  switch (status) {
    case 'disconnected':
      return {
        label: 'Disconnected',
        dot: 'bg-[var(--status-danger-dot)]',
        hint: 'Simulated disconnected daemon state (no live socket connection)',
      };
    case 'degraded':
      return {
        label: 'Degraded',
        dot: 'bg-[var(--status-pending-dot)]',
        hint: 'Simulated degraded telemetry or stale sync checkpoint',
      };
    case 'syncing':
      return {
        label: 'Syncing',
        dot: 'bg-accent',
        hint: 'Loading simulated Control Room overview telemetry',
      };
    default:
      return {
        label: 'Kernel ready',
        dot: 'bg-[var(--status-success-dot)]',
        hint: 'Deterministic frontend fixture mode — no live CloakKernel daemon connected',
      };
  }
}

export function TopHeader({
  pageTitle,
  kernelConnection,
  timeRange,
  onChangeTimeRange,
  scenario,
  onChangeScenario,
  lastSyncAt,
  pendingApprovalsCount,
  onOpenPendingShortcut,
  onOpenMobileNav,
}: TopHeaderProps) {
  const conn = connectionMeta(kernelConnection);

  return (
    <header className="sticky top-0 z-20 flex h-[var(--topbar-height)] shrink-0 items-center justify-between gap-3 border-b border-border-default bg-app px-3 sm:px-5">
      <div className="flex min-w-0 items-center gap-2.5">
        <button
          type="button"
          onClick={onOpenMobileNav}
          aria-label="Open navigation menu"
          className="inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-[var(--radius-md)] border border-border-default bg-surface text-text-secondary hover:bg-hover hover:text-text-primary lg:hidden"
        >
          <Menu className="h-4 w-4" />
        </button>

        <h1 className="truncate text-[14px] font-medium tracking-[-0.015em] text-text-primary">
          {pageTitle}
        </h1>

        <Tooltip>
          <TooltipTrigger asChild>
            <span
              tabIndex={0}
              className="hidden items-center gap-1.5 rounded-[var(--radius-sm)] border border-border-default bg-surface px-2 py-0.5 font-mono text-[11px] text-text-secondary sm:inline-flex"
            >
              <span className={cn('h-1.5 w-1.5 rounded-full', conn.dot)} aria-hidden />
              <span>{conn.label}</span>
            </span>
          </TooltipTrigger>
          <TooltipContent>{conn.hint}</TooltipContent>
        </Tooltip>

        {/* Unobtrusive fixture state selector for inspecting loading/empty/error states */}
        <select
          aria-label="Demonstration state"
          value={scenario}
          onChange={(e) => onChangeScenario(e.target.value as DemoScenario)}
          className="hidden h-6 cursor-pointer rounded-[var(--radius-sm)] border border-border-default bg-surface px-1.5 font-mono text-[11px] text-text-muted transition-colors hover:border-border-strong hover:text-text-primary md:inline-block"
        >
          {SCENARIO_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      <div className="flex shrink-0 items-center gap-2 sm:gap-3">
        {/* Time-range segmented selector */}
        <div
          role="group"
          aria-label="Telemetry time range"
          className="inline-flex items-center rounded-[var(--radius-md)] border border-border-default bg-surface p-0.5"
        >
          {TIME_RANGES.map((range) => {
            const active = range === timeRange;
            return (
              <button
                key={range}
                type="button"
                aria-pressed={active}
                onClick={() => onChangeTimeRange(range)}
                className={cn(
                  'h-5.5 cursor-pointer rounded-[3px] px-2 font-mono text-[11px] transition-colors',
                  active
                    ? 'bg-active font-medium text-text-primary'
                    : 'text-text-muted hover:text-text-primary',
                )}
              >
                {range}
              </button>
            );
          })}
        </div>

        {/* Last synchronization timestamp */}
        <Tooltip>
          <TooltipTrigger asChild>
            <span
              tabIndex={0}
              className="hidden font-mono text-[11px] text-text-muted tabular-nums md:inline"
            >
              {lastSyncAt ? `Sync ${formatUtcTime(lastSyncAt)}` : 'No sync'}
            </span>
          </TooltipTrigger>
          <TooltipContent>
            {lastSyncAt
              ? `Last simulated checkpoint: ${formatUtcShort(lastSyncAt)}`
              : 'No telemetry checkpoint available in disconnected state'}
          </TooltipContent>
        </Tooltip>

        {/* Pending approvals quick-jump */}
        <button
          type="button"
          onClick={onOpenPendingShortcut}
          aria-label={`Jump to pending approvals (${pendingApprovalsCount})`}
          className={cn(
            'inline-flex h-7 cursor-pointer items-center gap-1.5 rounded-[var(--radius-md)] border px-2 font-mono text-[11px] transition-colors',
            pendingApprovalsCount > 0
              ? 'border-[var(--status-pending-border)] bg-[var(--status-pending-bg)] text-pending hover:brightness-110'
              : 'border-border-default bg-surface text-text-secondary hover:bg-hover hover:text-text-primary',
          )}
        >
          <BellRing className="h-3 w-3" />
          <span className="tabular-nums">{pendingApprovalsCount}</span>
          <span className="hidden sm:inline">pending</span>
        </button>

        <Badge variant="outline" className="hidden 2xl:inline-flex">
          Fixture Mode
        </Badge>
      </div>
    </header>
  );
}
