import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

export interface SectionPanelProps {
  readonly id?: string;
  readonly title: string;
  readonly subtitle?: string;
  readonly action?: ReactNode;
  readonly children: ReactNode;
  readonly className?: string;
  readonly contentClassName?: string;
}

export function SectionPanel({
  id,
  title,
  subtitle,
  action,
  children,
  className,
  contentClassName,
}: SectionPanelProps) {
  return (
    <section
      id={id}
      className={cn(
        'flex flex-col overflow-hidden rounded-[var(--radius-lg)] border border-border-default bg-surface',
        className,
      )}
    >
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-2 border-b border-border-default px-3.5 py-2">
        <div className="flex min-w-0 items-baseline gap-2.5">
          <h2 className="text-[13px] font-medium tracking-[-0.01em] text-text-primary">{title}</h2>
          {subtitle ? (
            <span className="truncate font-mono text-[11px] text-text-muted">{subtitle}</span>
          ) : null}
        </div>
        {action ? <div className="flex shrink-0 items-center gap-2">{action}</div> : null}
      </div>
      <div className={cn('flex-1', contentClassName)}>{children}</div>
    </section>
  );
}
