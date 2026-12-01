import { ArrowUpRight, CheckCircle2, Clock } from 'lucide-react';
import { SectionPanel } from '@/components/common/SectionPanel';
import { RiskClassPill } from '@/components/common/StatusBadge';
import { TruncatedValue } from '@/components/common/TruncatedValue';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { formatCountdownSeconds, formatUtcTime, truncateIdentifier } from '@/lib/format';
import type { PendingApprovalRecord } from '@/types';

export interface PendingApprovalsListProps {
  readonly approvals: readonly PendingApprovalRecord[];
  readonly loading: boolean;
  readonly disconnected: boolean;
  readonly selectedApprovalId: string | null;
  readonly onReviewApproval: (approval: PendingApprovalRecord) => void;
}

export function PendingApprovalsList({
  approvals,
  loading,
  disconnected,
  selectedApprovalId,
  onReviewApproval,
}: PendingApprovalsListProps) {
  return (
    <SectionPanel
      id="pending-approvals"
      title="Pending approvals"
      subtitle="Human review queue"
      action={
        approvals.length > 0 && !disconnected ? (
          <Badge variant="pending" className="tabular-nums">
            {approvals.length} awaiting
          </Badge>
        ) : undefined
      }
      contentClassName="flex flex-col"
    >
      {loading ? (
        <div className="divide-y divide-border-subtle">
          {[0, 1, 2].map((idx) => (
            <div key={idx} className="space-y-2 px-3.5 py-3">
              <div className="flex items-center justify-between">
                <Skeleton className="h-4 w-40" />
                <Skeleton className="h-5 w-14" />
              </div>
              <Skeleton className="h-3.5 w-56" />
            </div>
          ))}
        </div>
      ) : disconnected ? (
        <div className="flex flex-1 items-center justify-center px-4 py-10 text-center">
          <p className="font-mono text-xs text-text-muted">
            Approval queue unreachable while CloakKernel daemon is offline.
          </p>
        </div>
      ) : approvals.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center gap-1.5 px-4 py-10 text-center">
          <CheckCircle2 className="h-4 w-4 text-success" />
          <p className="text-xs font-medium text-text-primary">No pending approvals</p>
          <p className="max-w-xs text-[11px] text-text-muted">
            Outward writes, untrusted transfers, and DriftWatch pin changes appear here for explicit
            inspection.
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-border-subtle" aria-label="Pending approval items">
          {approvals.map((item) => {
            const isSelected = selectedApprovalId === item.id;
            return (
              <li
                key={item.id}
                className={
                  isSelected
                    ? 'bg-active px-3.5 py-2.5 transition-colors'
                    : 'px-3.5 py-2.5 transition-colors hover:bg-hover'
                }
              >
                <div className="flex items-start justify-between gap-2.5">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="truncate font-mono text-[12.5px] font-medium text-text-primary">
                        {item.toolName}
                      </span>
                      <RiskClassPill
                        reversibility={item.reversibility}
                        riskLevel={item.riskLevel}
                      />
                    </div>

                    <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[11px] text-text-muted">
                      <span>{item.targetServer}</span>
                      <span aria-hidden>·</span>
                      <span>{item.agentLabel}</span>
                      <TruncatedValue
                        value={item.sessionId}
                        display={truncateIdentifier(item.sessionId, 9, 4)}
                        className="text-[11px] text-text-muted"
                      />
                    </div>

                    <div className="flex flex-wrap items-center gap-x-2.5 font-mono text-[11px] text-text-subtle tabular-nums">
                      <span>Req {formatUtcTime(item.requestedAt)}</span>
                      <span className="inline-flex items-center gap-1 text-pending">
                        <Clock className="h-3 w-3" />
                        <span>exp {formatCountdownSeconds(item.expiresInSeconds)}</span>
                      </span>
                    </div>
                  </div>

                  <Button
                    variant="secondary"
                    size="xs"
                    onClick={() => onReviewApproval(item)}
                    className="shrink-0"
                  >
                    <span>Review</span>
                    <ArrowUpRight className="h-3 w-3 text-text-muted" />
                  </Button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </SectionPanel>
  );
}
