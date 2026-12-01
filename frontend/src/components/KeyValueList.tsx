import type { ReactNode } from 'react';
import { cn } from '@/lib/cn';

export interface KeyValueItem {
  readonly label: string;
  readonly value: ReactNode;
}

export interface KeyValueListProps {
  readonly items: readonly KeyValueItem[];
  readonly className?: string;
}

export function KeyValueList({ items, className }: KeyValueListProps) {
  return (
    <dl className={cn('divide-y divide-border-subtle', className)}>
      {items.map((item) => (
        <div
          key={item.label}
          className="flex items-center justify-between gap-4 py-2 first:pt-0 last:pb-0"
        >
          <dt className="text-xs text-text-muted">{item.label}</dt>
          <dd className="min-w-0 truncate text-right font-mono text-xs text-text-primary tabular-nums">
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}
