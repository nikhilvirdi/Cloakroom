import { Slot } from '@radix-ui/react-slot';
import { cva, type VariantProps } from 'class-variance-authority';
import type { ButtonHTMLAttributes } from 'react';
import { cn } from '@/lib/cn';

const buttonVariants = cva(
  'inline-flex shrink-0 cursor-pointer items-center justify-center rounded-[var(--radius-md)] border font-medium whitespace-nowrap transition-colors duration-150 focus-visible:outline-none disabled:pointer-events-none disabled:opacity-45',
  {
    variants: {
      variant: {
        default: 'border-transparent bg-accent text-accent-fg hover:bg-accent-hover',
        secondary:
          'border-border-default bg-surface text-text-primary hover:border-border-strong hover:bg-hover',
        outline:
          'border-border-default bg-transparent text-text-secondary hover:border-border-strong hover:bg-hover hover:text-text-primary',
        ghost:
          'border-transparent bg-transparent text-text-secondary hover:bg-hover hover:text-text-primary',
        destructive:
          'border-[var(--status-danger-border)] bg-[var(--status-danger-bg)] text-danger hover:brightness-110',
      },
      size: {
        xs: 'h-6 gap-1 px-2 text-[11px]',
        sm: 'h-7 gap-1.5 px-2.5 text-xs',
        md: 'h-8 gap-2 px-3 text-[13px]',
        icon: 'h-7 w-7 p-0',
      },
    },
    defaultVariants: {
      variant: 'secondary',
      size: 'sm',
    },
  },
);

export interface ButtonProps
  extends ButtonHTMLAttributes<HTMLButtonElement>, VariantProps<typeof buttonVariants> {
  readonly asChild?: boolean;
}

export function Button({
  className,
  variant,
  size,
  asChild = false,
  type = 'button',
  ...props
}: ButtonProps) {
  const Comp = asChild ? Slot : 'button';
  return (
    <Comp
      {...(asChild ? {} : { type })}
      className={cn(buttonVariants({ variant, size }), className)}
      {...props}
    />
  );
}
