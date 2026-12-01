import { useState } from 'react';
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { SectionPanel } from '@/components/common/SectionPanel';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/cn';
import { formatCount, formatUtcShort } from '@/lib/format';
import type { ActivityTimeBucket, TimeRangeKey } from '@/types';

type SeriesKey = 'successful' | 'blocked' | 'failed' | 'pending';

interface SeriesConfig {
  readonly key: SeriesKey;
  readonly label: string;
  readonly stroke: string;
  readonly dashed?: boolean;
}

const SERIES_CONFIG: readonly SeriesConfig[] = [
  { key: 'successful', label: 'Successful', stroke: 'var(--status-success-dot)' },
  { key: 'blocked', label: 'Blocked', stroke: 'var(--status-danger-dot)' },
  { key: 'failed', label: 'Failed', stroke: 'var(--status-uncertain-dot)', dashed: true },
  { key: 'pending', label: 'Pending', stroke: 'var(--status-pending-dot)' },
];

interface TooltipPayloadEntry {
  readonly dataKey?: string;
  readonly value?: number;
  readonly color?: string;
  readonly name?: string;
  readonly payload?: ActivityTimeBucket;
}

function CustomActivityTooltip({
  active,
  payload,
}: {
  readonly active?: boolean;
  readonly payload?: readonly TooltipPayloadEntry[];
}) {
  if (!active || !payload || payload.length === 0) {
    return null;
  }
  const bucket = payload[0]?.payload;
  return (
    <div className="min-w-[168px] rounded-[var(--radius-md)] border border-border-default bg-surface-elevated px-2.5 py-2 font-mono text-[11px]">
      <div className="mb-1.5 border-b border-border-subtle pb-1 text-text-primary">
        {bucket ? formatUtcShort(bucket.isoTimestamp) : 'Interval'}
      </div>
      <div className="space-y-1">
        {payload.map((entry) => (
          <div key={entry.dataKey} className="flex items-center justify-between gap-4">
            <span className="inline-flex items-center gap-1.5 text-text-secondary">
              <span
                className="h-1.5 w-1.5 rounded-full"
                style={{ backgroundColor: entry.color }}
                aria-hidden
              />
              <span>{entry.name}</span>
            </span>
            <span className="font-medium text-text-primary tabular-nums">
              {formatCount(entry.value ?? 0)}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}

export interface ExecutionActivityChartProps {
  readonly series: readonly ActivityTimeBucket[];
  readonly timeRange: TimeRangeKey;
  readonly loading: boolean;
  readonly disconnected: boolean;
}

export function ExecutionActivityChart({
  series,
  timeRange,
  loading,
  disconnected,
}: ExecutionActivityChartProps) {
  const [visibleSeries, setVisibleSeries] = useState<Record<SeriesKey, boolean>>({
    successful: true,
    blocked: true,
    failed: true,
    pending: true,
  });

  function toggleSeries(key: SeriesKey) {
    setVisibleSeries((prev) => {
      const activeCount = Object.values(prev).filter(Boolean).length;
      if (activeCount === 1 && prev[key]) {
        return prev;
      }
      return { ...prev, [key]: !prev[key] };
    });
  }

  const hasData =
    series.length > 0 &&
    series.some((point) => point.successful + point.blocked + point.failed + point.pending > 0);

  return (
    <SectionPanel
      title="Execution activity"
      subtitle={`Tool invocation outcomes (${timeRange})`}
      action={
        <div
          className="flex flex-wrap items-center gap-1.5"
          role="group"
          aria-label="Toggle outcome series"
        >
          {SERIES_CONFIG.map((item) => {
            const active = visibleSeries[item.key];
            return (
              <button
                key={item.key}
                type="button"
                aria-pressed={active}
                onClick={() => toggleSeries(item.key)}
                className={cn(
                  'inline-flex h-6 cursor-pointer items-center gap-1.5 rounded-[var(--radius-sm)] border px-2 font-mono text-[11px] transition-colors',
                  active
                    ? 'border-border-default bg-surface-elevated text-text-primary'
                    : 'border-transparent bg-transparent text-text-subtle hover:text-text-secondary',
                )}
              >
                <span
                  className={cn('h-1.5 w-1.5 rounded-full', !active && 'opacity-35')}
                  style={{ backgroundColor: item.stroke }}
                  aria-hidden
                />
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>
      }
      contentClassName="p-3.5"
    >
      {loading ? (
        <div className="flex h-[230px] flex-col justify-between py-2">
          <Skeleton className="h-4 w-32" />
          <Skeleton className="h-36 w-full" />
          <Skeleton className="h-3 w-full" />
        </div>
      ) : disconnected ? (
        <div className="flex h-[230px] items-center justify-center rounded-[var(--radius-md)] border border-dashed border-border-default bg-app/40 px-4 text-center">
          <p className="font-mono text-xs text-text-muted">
            Execution telemetry disconnected. Restore daemon stream to render chart buckets.
          </p>
        </div>
      ) : !hasData ? (
        <div className="flex h-[230px] items-center justify-center rounded-[var(--radius-md)] border border-dashed border-border-default bg-app/40 px-4 text-center">
          <p className="font-mono text-xs text-text-muted">
            No tool invocations observed in the {timeRange} window.
          </p>
        </div>
      ) : (
        <div className="h-[230px] w-full">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={[...series]} margin={{ top: 8, right: 8, left: -18, bottom: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--chart-grid)" strokeDasharray="2 2" />
              <XAxis
                dataKey="label"
                tickLine={false}
                axisLine={{ stroke: 'var(--chart-grid)' }}
                tick={{ fill: 'var(--chart-axis)', fontSize: 11, fontFamily: 'var(--font-mono)' }}
                dy={6}
              />
              <YAxis
                allowDecimals={false}
                tickLine={false}
                axisLine={false}
                tick={{ fill: 'var(--chart-axis)', fontSize: 11, fontFamily: 'var(--font-mono)' }}
              />
              <Tooltip
                cursor={{ stroke: 'var(--border-strong)', strokeWidth: 1 }}
                content={<CustomActivityTooltip />}
              />
              {SERIES_CONFIG.map((item) =>
                visibleSeries[item.key] ? (
                  <Line
                    key={item.key}
                    type="monotone"
                    dataKey={item.key}
                    name={item.label}
                    stroke={item.stroke}
                    strokeWidth={1.65}
                    strokeDasharray={item.dashed ? '4 3' : undefined}
                    dot={false}
                    activeDot={{ r: 3.5, strokeWidth: 0, fill: item.stroke }}
                    isAnimationActive={false}
                  />
                ) : null,
              )}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
    </SectionPanel>
  );
}
