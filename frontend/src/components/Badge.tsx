import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

export type BadgeVariant = 'neutral' | 'verified' | 'caution' | 'danger' | 'cloaked' | 'outline';

const VARIANT_CLASSES: Record<BadgeVariant, string> = {
  neutral: 'bg-surface border-border-default text-text-secondary',
  verified:
    'bg-[var(--status-verified-bg)] border-[var(--status-verified-border)] text-[var(--status-verified)]',
  caution:
    'bg-[var(--status-caution-bg)] border-[var(--status-caution-border)] text-[var(--status-caution)]',
  danger:
    'bg-[var(--status-danger-bg)] border-[var(--status-danger-border)] text-[var(--status-danger)]',
  cloaked:
    'bg-[var(--status-cloaked-bg)] border-[var(--status-cloaked-border)] text-[var(--status-cloaked)]',
  outline: 'bg-transparent border-border-subtle text-text-muted',
};

export interface BadgeProps {
  readonly variant?: BadgeVariant;
  readonly children: ReactNode;
  readonly className?: string;
}

export function Badge({ variant = 'neutral', children, className }: BadgeProps) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-[var(--radius-sm)] border px-1.5 py-0.5 font-mono text-[11px] leading-tight tracking-[0.01em] whitespace-nowrap',
        VARIANT_CLASSES[variant],
        className,
      )}
    >
      {children}
    </span>
  );
}
