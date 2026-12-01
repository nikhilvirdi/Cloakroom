import { cn } from '@/lib/cn';

export type IndicatorState = 'online' | 'pending' | 'degraded' | 'offline';

const DOT_CLASSES: Record<IndicatorState, string> = {
  online: 'bg-verified',
  pending: 'bg-caution',
  degraded: 'bg-danger',
  offline: 'bg-text-subtle',
};

export interface StatusIndicatorProps {
  readonly state: IndicatorState;
  readonly label: string;
  readonly className?: string;
}

export function StatusIndicator({ state, label, className }: StatusIndicatorProps) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-2 font-mono text-xs text-text-secondary',
        className,
      )}
    >
      <span className={cn('h-1.5 w-1.5 shrink-0 rounded-full', DOT_CLASSES[state])} aria-hidden />
      <span>{label}</span>
    </span>
  );
}
