import { cva, type VariantProps } from 'class-variance-authority';
import type { HTMLAttributes } from 'react';
import { cn } from '@/lib/cn';

const badgeVariants = cva(
  'inline-flex items-center gap-1 rounded-[var(--radius-sm)] border px-1.5 py-0.5 font-mono text-[11px] leading-none whitespace-nowrap tracking-[0.01em]',
  {
    variants: {
      variant: {
        neutral: 'border-border-default bg-[var(--status-neutral-bg)] text-text-secondary',
        accent: 'border-[var(--accent-border)] bg-[var(--accent-soft)] text-accent',
        success: 'border-[var(--status-success-border)] bg-[var(--status-success-bg)] text-success',
        pending: 'border-[var(--status-pending-border)] bg-[var(--status-pending-bg)] text-pending',
        danger: 'border-[var(--status-danger-border)] bg-[var(--status-danger-bg)] text-danger',
        uncertain:
          'border-[var(--status-uncertain-border)] bg-[var(--status-uncertain-bg)] text-uncertain',
        restored:
          'border-[var(--status-restored-border)] bg-[var(--status-restored-bg)] text-restored',
        outline: 'border-border-subtle bg-transparent text-text-muted',
      },
    },
    defaultVariants: {
      variant: 'neutral',
    },
  },
);

export interface BadgeProps
  extends HTMLAttributes<HTMLSpanElement>, VariantProps<typeof badgeVariants> {}

export function Badge({ className, variant, ...props }: BadgeProps) {
  return <span className={cn(badgeVariants({ variant }), className)} {...props} />;
}
