import { ShieldAlert } from 'lucide-react';
import { CodeBlock } from '@/components/common/CodeBlock';
import {
  ExecutionStatusPill,
  RiskClassPill,
  TransactionStatusPill,
} from '@/components/common/StatusBadge';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Sheet,
  SheetCloseButton,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { formatCountdownSeconds, formatDurationMs, formatUtcShort } from '@/lib/format';
import type { ExecutionRecord, PendingApprovalRecord, TransactionRecord } from '@/types';

function DetailRow({ label, value }: { readonly label: string; readonly value: string }) {
  return (
    <div className="flex items-baseline justify-between gap-4 border-b border-border-subtle py-2 last:border-b-0">
      <dt className="shrink-0 text-xs text-text-muted">{label}</dt>
      <dd className="min-w-0 truncate text-right font-mono text-xs text-text-primary tabular-nums">
        {value}
      </dd>
    </div>
  );
}

export interface ApprovalInspectorDrawerProps {
  readonly approval: PendingApprovalRecord | null;
  readonly onClose: () => void;
}

export function ApprovalInspectorDrawer({ approval, onClose }: ApprovalInspectorDrawerProps) {
  return (
    <Sheet open={approval !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right">
        {approval ? (
          <>
            <SheetHeader>
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <SheetTitle className="truncate font-mono">{approval.toolName}</SheetTitle>
                  <RiskClassPill
                    reversibility={approval.reversibility}
                    riskLevel={approval.riskLevel}
                  />
                </div>
                <SheetDescription>Pending authorization challenge · {approval.id}</SheetDescription>
              </div>
              <SheetCloseButton />
            </SheetHeader>

            <div className="flex-1 space-y-4 overflow-y-auto p-4">
              <div className="rounded-[var(--radius-md)] border border-[var(--status-pending-border)] bg-[var(--status-pending-bg)] px-3 py-2 text-xs text-text-secondary">
                <div className="flex items-center gap-1.5 font-medium text-pending">
                  <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
                  <span>Demonstration review only</span>
                </div>
                <p className="mt-1 text-[11.5px] leading-relaxed text-text-secondary">
                  Authorizing or denying live MCP dispatches requires a digest-bound CloakKernel
                  control token over loopback HTTP. Mutations are disabled in fixture mode.
                </p>
              </div>

              <dl className="rounded-[var(--radius-md)] border border-border-default bg-app/50 px-3">
                <DetailRow label="Target server" value={approval.targetServer} />
                <DetailRow
                  label="Agent / session"
                  value={`${approval.agentLabel} · ${approval.sessionId}`}
                />
                <DetailRow label="Sink class" value={approval.sink} />
                <DetailRow label="WAL entry" value={approval.walEntryId} />
                <DetailRow label="Requested at" value={formatUtcShort(approval.requestedAt)} />
                <DetailRow
                  label="Expiry window"
                  value={`${formatCountdownSeconds(approval.expiresInSeconds)} (${formatUtcShort(approval.expiresAt)})`}
                />
              </dl>

              <div className="space-y-1.5">
                <h3 className="font-mono text-[11px] tracking-[0.04em] text-text-muted uppercase">
                  Policy disposition & destination flags
                </h3>
                <p className="text-xs leading-relaxed text-text-secondary">
                  {approval.destinationNote}
                </p>
                <div className="flex flex-wrap gap-1.5 pt-0.5">
                  <Badge variant="neutral">{approval.policyRule}</Badge>
                  {approval.destinationFlags.map((flag) => (
                    <Badge key={flag} variant="pending">
                      {flag}
                    </Badge>
                  ))}
                  {approval.taintLineage.map((source) => (
                    <Badge key={source} variant="danger">
                      Taint: {source}
                    </Badge>
                  ))}
                </div>
              </div>

              <div className="space-y-2">
                <h3 className="font-mono text-[11px] tracking-[0.04em] text-text-muted uppercase">
                  Cloaked payload preview (original values masked)
                </h3>
                <CodeBlock
                  label="cloaked_arguments.json"
                  content={approval.cloakedPayloadPreview}
                  copyable
                />
                <CodeBlock label="payload_sha256" content={approval.payloadSha256} copyable />
              </div>
            </div>

            <div className="flex items-center justify-between gap-2 border-t border-border-default px-4 py-3">
              <span className="font-mono text-[11px] text-text-muted">
                Read-only fixture boundary
              </span>
              <div className="flex items-center gap-2">
                <Tooltip>
                  <TooltipTrigger asChild>
                    <span tabIndex={0}>
                      <Button variant="destructive" size="sm" disabled>
                        Deny
                      </Button>
                    </span>
                  </TooltipTrigger>
                  <TooltipContent>
                    Disabled in fixture mode — requires live CloakKernel session token
                  </TooltipContent>
                </Tooltip>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <span tabIndex={0}>
                      <Button variant="default" size="sm" disabled>
                        Authorize
                      </Button>
                    </span>
                  </TooltipTrigger>
                  <TooltipContent>
                    Disabled in fixture mode — requires live CloakKernel session token
                  </TooltipContent>
                </Tooltip>
              </div>
            </div>
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

export interface ExecutionInspectorDrawerProps {
  readonly execution: ExecutionRecord | null;
  readonly onClose: () => void;
}

export function ExecutionInspectorDrawer({ execution, onClose }: ExecutionInspectorDrawerProps) {
  return (
    <Sheet open={execution !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right">
        {execution ? (
          <>
            <SheetHeader>
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <SheetTitle className="truncate font-mono">{execution.toolName}</SheetTitle>
                  <ExecutionStatusPill status={execution.status} />
                </div>
                <SheetDescription>
                  Execution {execution.id} · WAL {execution.walEntryId}
                </SheetDescription>
              </div>
              <SheetCloseButton />
            </SheetHeader>

            <div className="flex-1 space-y-4 overflow-y-auto p-4">
              <dl className="rounded-[var(--radius-md)] border border-border-default bg-app/50 px-3">
                <DetailRow label="Server" value={execution.serverId} />
                <DetailRow label="Session" value={execution.sessionId} />
                <DetailRow label="Timestamp" value={formatUtcShort(execution.timestamp)} />
                <DetailRow label="Duration" value={formatDurationMs(execution.durationMs)} />
                <DetailRow
                  label="Effect & sink"
                  value={`${execution.reversibility} · ${execution.sink}`}
                />
                <DetailRow label="Policy action" value={execution.policyAction} />
                <DetailRow label="Reason code" value={execution.reasonCode} />
                <DetailRow
                  label="Masked entities"
                  value={`${execution.maskedEntitiesCount} placeholder handles`}
                />
              </dl>

              <div className="space-y-2">
                <h3 className="font-mono text-[11px] tracking-[0.04em] text-text-muted uppercase">
                  Cloaked cloud-boundary view
                </h3>
                <CodeBlock
                  label="cloaked_arguments.json"
                  content={execution.cloakedArgsPreview}
                  copyable
                />
                <CodeBlock
                  label="cloaked_result.json"
                  content={execution.cloakedResultPreview}
                  copyable
                />
              </div>
            </div>
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}

export interface TransactionInspectorDrawerProps {
  readonly transaction: TransactionRecord | null;
  readonly onClose: () => void;
}

export function TransactionInspectorDrawer({
  transaction,
  onClose,
}: TransactionInspectorDrawerProps) {
  return (
    <Sheet open={transaction !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent side="right">
        {transaction ? (
          <>
            <SheetHeader>
              <div className="min-w-0 space-y-1">
                <div className="flex flex-wrap items-center gap-2">
                  <SheetTitle className="truncate font-mono">{transaction.txId}</SheetTitle>
                  <TransactionStatusPill status={transaction.status} />
                </div>
                <SheetDescription>
                  WAL sequence #{transaction.seqNo} · {transaction.toolName}
                </SheetDescription>
              </div>
              <SheetCloseButton />
            </SheetHeader>

            <div className="flex-1 space-y-4 overflow-y-auto p-4">
              <dl className="rounded-[var(--radius-md)] border border-border-default bg-app/50 px-3">
                <DetailRow
                  label="Tool & server"
                  value={`${transaction.toolName} (${transaction.serverId})`}
                />
                <DetailRow label="Session" value={transaction.sessionId} />
                <DetailRow label="Reversibility" value={transaction.reversibility} />
                <DetailRow label="Recorded at" value={formatUtcShort(transaction.timestamp)} />
                <DetailRow label="Undo eligibility" value={transaction.undoEligibilityLabel} />
              </dl>

              <div className="rounded-[var(--radius-md)] border border-border-default bg-app/50 px-3 py-2.5 text-xs leading-relaxed text-text-secondary">
                {transaction.undoReason}
              </div>

              <div className="space-y-2">
                <h3 className="font-mono text-[11px] tracking-[0.04em] text-text-muted uppercase">
                  Cryptographic chain & snapshot checksums
                </h3>
                <CodeBlock label="payload_sha256" content={transaction.payloadSha256} copyable />
                <CodeBlock
                  label="prev_hash -> entry_hash"
                  content={`${transaction.prevHash}\n${transaction.entryHash}`}
                  copyable
                />
                {transaction.preSnapshotChecksum || transaction.postSnapshotChecksum ? (
                  <CodeBlock
                    label="snapshot_checksums (pre / post)"
                    content={`pre:  ${transaction.preSnapshotChecksum ?? 'none'}\npost: ${transaction.postSnapshotChecksum ?? 'none'}`}
                    copyable
                  />
                ) : null}
              </div>
            </div>

            <div className="flex items-center justify-between gap-2 border-t border-border-default px-4 py-3">
              <span className="font-mono text-[11px] text-text-muted">
                {transaction.undoAvailable
                  ? 'Snapshot LIFO rollback eligible'
                  : 'Reversal unavailable for this operation'}
              </span>
              <Tooltip>
                <TooltipTrigger asChild>
                  <span tabIndex={0}>
                    <Button variant="secondary" size="sm" disabled>
                      Execute LIFO Undo
                    </Button>
                  </span>
                </TooltipTrigger>
                <TooltipContent>
                  Disabled in fixture mode — requires live SnapshotPort & LedgerPort verification
                </TooltipContent>
              </Tooltip>
            </div>
          </>
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
