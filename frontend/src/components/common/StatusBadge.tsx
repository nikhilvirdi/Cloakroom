import { cn } from '@/lib/cn';
import type {
  ApprovalRiskLevel,
  ExecutionOutcome,
  InfraHealthStatus,
  ReversibilityClass,
  TransactionOutcome,
} from '@/types';

const EXECUTION_META: Record<
  ExecutionOutcome,
  { readonly label: string; readonly dot: string; readonly text: string }
> = {
  success: {
    label: 'Success',
    dot: 'bg-[var(--status-success-dot)]',
    text: 'text-success',
  },
  blocked: {
    label: 'Blocked',
    dot: 'bg-[var(--status-danger-dot)]',
    text: 'text-danger',
  },
  failed: {
    label: 'Failed',
    dot: 'bg-[var(--status-danger-dot)]',
    text: 'text-danger',
  },
  pending: {
    label: 'Pending',
    dot: 'bg-[var(--status-pending-dot)]',
    text: 'text-pending',
  },
};

export function ExecutionStatusPill({ status }: { readonly status: ExecutionOutcome }) {
  const meta = EXECUTION_META[status];
  return (
    <span className={cn('inline-flex items-center gap-1.5 font-mono text-[11px]', meta.text)}>
      <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', meta.dot)} aria-hidden />
      <span>{meta.label}</span>
    </span>
  );
}

const TX_META: Record<
  TransactionOutcome,
  { readonly label: string; readonly dot: string; readonly classes: string }
> = {
  committed: {
    label: 'Committed',
    dot: 'bg-[var(--status-success-dot)]',
    classes: 'border-[var(--status-success-border)] bg-[var(--status-success-bg)] text-success',
  },
  failed: {
    label: 'Failed',
    dot: 'bg-[var(--status-danger-dot)]',
    classes: 'border-[var(--status-danger-border)] bg-[var(--status-danger-bg)] text-danger',
  },
  uncertain: {
    label: 'Uncertain',
    dot: 'bg-[var(--status-uncertain-dot)]',
    classes:
      'border-[var(--status-uncertain-border)] bg-[var(--status-uncertain-bg)] text-uncertain',
  },
  restored: {
    label: 'Restored',
    dot: 'bg-[var(--status-restored-dot)]',
    classes: 'border-[var(--status-restored-border)] bg-[var(--status-restored-bg)] text-restored',
  },
  compensated: {
    label: 'Compensated',
    dot: 'bg-[var(--status-restored-dot)]',
    classes: 'border-[var(--status-restored-border)] bg-[var(--status-restored-bg)] text-restored',
  },
};

export function TransactionStatusPill({ status }: { readonly status: TransactionOutcome }) {
  const meta = TX_META[status];
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 rounded-[var(--radius-sm)] border px-1.5 py-0.5 font-mono text-[11px] leading-none',
        meta.classes,
      )}
    >
      <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', meta.dot)} aria-hidden />
      <span>{meta.label}</span>
    </span>
  );
}

const HEALTH_META: Record<
  InfraHealthStatus,
  { readonly label: string; readonly dot: string; readonly text: string }
> = {
  healthy: {
    label: 'Healthy',
    dot: 'bg-[var(--status-success-dot)]',
    text: 'text-success',
  },
  degraded: {
    label: 'Degraded',
    dot: 'bg-[var(--status-pending-dot)]',
    text: 'text-pending',
  },
  unavailable: {
    label: 'Unavailable',
    dot: 'bg-[var(--status-danger-dot)]',
    text: 'text-danger',
  },
  unknown: {
    label: 'Unknown',
    dot: 'bg-[var(--status-neutral-dot)]',
    text: 'text-text-muted',
  },
};

export function InfraHealthPill({ status }: { readonly status: InfraHealthStatus }) {
  const meta = HEALTH_META[status];
  return (
    <span className={cn('inline-flex items-center gap-1.5 font-mono text-[11px]', meta.text)}>
      <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', meta.dot)} aria-hidden />
      <span>{meta.label}</span>
    </span>
  );
}

const RISK_CLASSES: Record<ApprovalRiskLevel, string> = {
  critical: 'border-[var(--status-danger-border)] bg-[var(--status-danger-bg)] text-danger',
  high: 'border-[var(--status-uncertain-border)] bg-[var(--status-uncertain-bg)] text-uncertain',
  medium: 'border-[var(--status-pending-border)] bg-[var(--status-pending-bg)] text-pending',
  low: 'border-border-default bg-[var(--status-neutral-bg)] text-text-secondary',
};

export function RiskClassPill({
  reversibility,
  riskLevel,
}: {
  readonly reversibility: ReversibilityClass;
  readonly riskLevel?: ApprovalRiskLevel;
}) {
  if (!riskLevel) {
    return (
      <span className="inline-flex items-center rounded-[var(--radius-sm)] border border-border-default bg-[var(--status-neutral-bg)] px-1.5 py-0.5 font-mono text-[11px] leading-none text-text-secondary">
        {reversibility}
      </span>
    );
  }
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-[var(--radius-sm)] border px-1.5 py-0.5 font-mono text-[11px] leading-none uppercase',
        RISK_CLASSES[riskLevel],
      )}
    >
      <span>{reversibility}</span>
      <span aria-hidden>·</span>
      <span>{riskLevel}</span>
    </span>
  );
}
