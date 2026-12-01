import type { LucideIcon } from 'lucide-react';
import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

export interface EmptyStateProps {
  readonly icon?: LucideIcon;
  readonly title: string;
  readonly description: string;
  readonly action?: ReactNode;
  readonly className?: string;
}

export function EmptyState({ icon: Icon, title, description, action, className }: EmptyStateProps) {
  return (
    <div
      className={cn(
        'flex flex-col items-center justify-center rounded-[var(--radius-lg)] border border-dashed border-border-default bg-panel px-6 py-10 text-center',
        className,
      )}
    >
      {Icon ? (
        <div className="mb-3 flex h-8 w-8 items-center justify-center rounded-[var(--radius-md)] border border-border-subtle bg-surface text-text-muted">
          <Icon className="h-4 w-4" />
        </div>
      ) : null}
      <p className="text-sm font-medium text-text-primary">{title}</p>
      <p className="mt-1 max-w-md text-xs leading-relaxed text-text-muted">{description}</p>
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}
