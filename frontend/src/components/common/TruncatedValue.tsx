import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { cn } from '@/lib/cn';

export interface TruncatedValueProps {
  readonly value: string;
  readonly display?: string;
  readonly className?: string;
}

export function TruncatedValue({ value, display, className }: TruncatedValueProps) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <span
          tabIndex={0}
          className={cn(
            'inline-block max-w-full cursor-default truncate font-mono text-[12px] underline decoration-border-default decoration-dotted underline-offset-2 focus:outline-none',
            className,
          )}
        >
          {display ?? value}
        </span>
      </TooltipTrigger>
      <TooltipContent>{value}</TooltipContent>
    </Tooltip>
  );
}
