import type { HTMLAttributes } from 'react';
import { cva, type VariantProps } from 'class-variance-authority';
import { cn } from '@/lib/utils';

export const badgeVariants = cva(
  'inline-flex items-center gap-1 rounded-none px-2 py-0.5 text-xs font-medium',
  {
    variants: {
      variant: {
        neutral: 'on-tint bg-muted text-muted-foreground',
        primary: 'bg-primary/10 text-primary',
        success: 'bg-emerald-500/10 text-emerald-700 dark:text-emerald-400',
        info: 'bg-sky-500/10 text-sky-700 dark:text-sky-400',
        destructive: 'bg-destructive/10 text-destructive',
        warning: 'bg-amber-500/10 text-amber-600 dark:text-amber-400',
        outline: 'border border-border text-muted-foreground',
      },
      /** Identifiers, prefixes, encodings: monospace. */
      mono: { true: 'font-mono', false: '' },
    },
    defaultVariants: { variant: 'neutral', mono: false },
  }
);

export function Badge({
  className,
  variant,
  mono,
  ...props
}: HTMLAttributes<HTMLSpanElement> & VariantProps<typeof badgeVariants>) {
  return <span className={cn(badgeVariants({ variant, mono }), className)} {...props} />;
}

/**
 * A mark on the corner of an icon button: a count ("3", "99+"), or a dot when there is
 * none to show. Decorative: the button's accessible name says what it means. The button
 * must be `relative`.
 */
export function CountBadge({ count, className }: { count?: string | null; className?: string }) {
  return (
    <span
      aria-hidden="true"
      data-count-badge=""
      className={cn(
        'pointer-events-none absolute flex items-center justify-center rounded-full bg-destructive ring-2 ring-background',
        count
          ? '-end-1 -top-1 h-4 min-w-4 px-1 text-[10px] font-semibold leading-none text-destructive-foreground'
          : 'end-0.5 top-0.5 h-2 w-2',
        className
      )}
    >
      {count || null}
    </span>
  );
}
