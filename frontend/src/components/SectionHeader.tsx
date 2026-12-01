import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

export interface SectionHeaderProps {
  readonly title: string;
  readonly meta?: ReactNode;
  readonly className?: string;
}

export function SectionHeader({ title, meta, className }: SectionHeaderProps) {
  return (
    <div className={cn('flex items-center justify-between gap-3', className)}>
      <h2 className="font-mono text-[11px] tracking-[0.06em] text-text-muted uppercase">{title}</h2>
      {meta ? <div className="text-xs text-text-secondary">{meta}</div> : null}
    </div>
  );
}
