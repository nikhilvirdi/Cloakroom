import { ArrowRight, ShieldCheck } from 'lucide-react';
import { Link } from 'react-router';
import { SectionPanel } from '@/components/common/SectionPanel';
import { Badge } from '@/components/ui/badge';
import { Skeleton } from '@/components/ui/skeleton';
import { cn } from '@/lib/cn';
import { formatCount, formatUtcTime } from '@/lib/format';
import type { SecurityOverviewData } from '@/types';

export interface SecurityOverviewPanelProps {
  readonly security: SecurityOverviewData;
  readonly loading: boolean;
  readonly disconnected: boolean;
}

export function SecurityOverviewPanel({
  security,
  loading,
  disconnected,
}: SecurityOverviewPanelProps) {
  const rows = [
    {
      label: 'Protected identifiers',
      detail: 'Masked session handles (raw values withheld)',
      value: disconnected ? '—' : formatCount(security.protectedIdentifiersCount),
      tone: 'neutral' as const,
    },
    {
      label: 'Active tainted sessions',
      detail: 'Sessions carrying untrusted source lineage',
      value: disconnected ? '—' : formatCount(security.activeTaintedSessions),
      tone:
        security.activeTaintedSessions > 0 && !disconnected
          ? ('pending' as const)
          : ('neutral' as const),
    },
    {
      label: 'Blocked sensitive transfers',
      detail: 'Tripwire and open-world egress denials',
      value: disconnected ? '—' : formatCount(security.blockedSensitiveTransfers),
      tone:
        security.blockedSensitiveTransfers > 0 && !disconnected
          ? ('danger' as const)
          : ('neutral' as const),
    },
    {
      label: 'Quarantined tools or servers',
      detail: 'Schema or binding pin mismatches',
      value: disconnected ? '—' : formatCount(security.quarantinedToolsOrServers),
      tone:
        security.quarantinedToolsOrServers > 0 && !disconnected
          ? ('danger' as const)
          : ('neutral' as const),
    },
    {
      label: 'Outstanding security alerts',
      detail: 'Unresolved DriftWatch and taint notices',
      value: disconnected ? '—' : formatCount(security.outstandingAlertsCount),
      tone:
        security.outstandingAlertsCount > 0 && !disconnected
          ? ('pending' as const)
          : ('success' as const),
    },
  ];

  return (
    <SectionPanel
      title="Security overview"
      subtitle="Privacy & policy posture"
      action={
        <Link
          to="/security"
          className="inline-flex items-center gap-1 font-mono text-[11px] text-text-secondary transition-colors hover:text-text-primary"
        >
          <span>Security</span>
          <ArrowRight className="h-3 w-3" />
        </Link>
      }
    >
      {loading ? (
        <div className="divide-y divide-border-subtle">
          {[0, 1, 2, 3, 4].map((idx) => (
            <div key={idx} className="flex items-center justify-between px-3.5 py-2.5">
              <Skeleton className="h-4 w-44" />
              <Skeleton className="h-4 w-8" />
            </div>
          ))}
        </div>
      ) : (
        <div className="divide-y divide-border-subtle">
          {rows.map((row) => (
            <div key={row.label} className="flex items-center justify-between gap-3 px-3.5 py-2.5">
              <div className="min-w-0">
                <div className="text-[12.5px] font-medium text-text-primary">{row.label}</div>
                <div className="truncate font-mono text-[11px] text-text-muted">{row.detail}</div>
              </div>
              <Badge variant={row.tone} className="shrink-0 tabular-nums">
                {row.value}
              </Badge>
            </div>
          ))}

          {/* Outstanding inline alert summaries (zero unmasked values) */}
          {!disconnected ? (
            <div className="bg-app/35 px-3.5 py-2.5">
              {security.alerts.length === 0 ? (
                <div className="flex items-center gap-2 font-mono text-[11px] text-text-muted">
                  <ShieldCheck className="h-3.5 w-3.5 text-success" />
                  <span>No active security alerts</span>
                </div>
              ) : (
                <ul className="space-y-1.5" aria-label="Active security alerts">
                  {security.alerts.map((alert) => (
                    <li
                      key={alert.id}
                      className="flex items-start justify-between gap-2 text-[11px]"
                    >
                      <div className="flex min-w-0 items-start gap-2">
                        <span
                          className={cn(
                            'mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full',
                            alert.severity === 'high'
                              ? 'bg-[var(--status-danger-dot)]'
                              : 'bg-[var(--status-pending-dot)]',
                          )}
                          aria-hidden
                        />
                        <div className="min-w-0">
                          <div className="truncate text-text-primary">{alert.title}</div>
                          <div className="truncate font-mono text-text-muted">{alert.target}</div>
                        </div>
                      </div>
                      <span className="shrink-0 font-mono text-text-subtle tabular-nums">
                        {formatUtcTime(alert.detectedAt)}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          ) : null}
        </div>
      )}
    </SectionPanel>
  );
}
