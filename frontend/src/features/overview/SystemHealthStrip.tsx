import { ArrowRight } from 'lucide-react';
import { Link } from 'react-router';
import { SectionPanel } from '@/components/common/SectionPanel';
import { InfraHealthPill } from '@/components/common/StatusBadge';
import { Skeleton } from '@/components/ui/skeleton';
import { formatUtcTime } from '@/lib/format';
import type { SystemHealthRecord } from '@/types';

export interface SystemHealthStripProps {
  readonly items: readonly SystemHealthRecord[];
  readonly loading: boolean;
}

export function SystemHealthStrip({ items, loading }: SystemHealthStripProps) {
  return (
    <SectionPanel
      title="System health"
      subtitle="CloakKernel & local storage subsystems"
      action={
        <Link
          to="/servers"
          className="inline-flex items-center gap-1 font-mono text-[11px] text-text-secondary transition-colors hover:text-text-primary"
        >
          <span>Servers</span>
          <ArrowRight className="h-3 w-3" />
        </Link>
      }
    >
      {loading ? (
        <div className="grid grid-cols-1 gap-px bg-border-default sm:grid-cols-2 xl:grid-cols-3">
          {[0, 1, 2, 3, 4, 5].map((idx) => (
            <div key={idx} className="space-y-2 bg-surface px-3.5 py-3">
              <Skeleton className="h-4 w-36" />
              <Skeleton className="h-3.5 w-52" />
            </div>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-px bg-border-default sm:grid-cols-2 xl:grid-cols-3">
          {items.map((item) => (
            <div
              key={item.id}
              className="flex flex-col justify-between gap-2 bg-surface px-3.5 py-3"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-[12.5px] font-medium text-text-primary">
                  {item.component}
                </span>
                <InfraHealthPill status={item.status} />
              </div>

              <p className="text-xs leading-relaxed text-text-secondary">{item.summary}</p>

              <div className="flex items-center justify-between gap-2 pt-0.5 font-mono text-[11px] text-text-muted tabular-nums">
                <span>{item.metric}</span>
                <span>
                  {item.lastTelemetryAt
                    ? `Checked ${formatUtcTime(item.lastTelemetryAt)}`
                    : 'No telemetry signal'}
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </SectionPanel>
  );
}
