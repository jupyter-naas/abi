'use client';

import { useId } from 'react';
import { cn } from '@/lib/utils';

/**
 * On or off, done at once (no Save after it): a button with the switch role. `label` is its name for
 * a screen reader, what it turns on and not "on" or "off". A switch that is off limits stays in the
 * keyboard order, and says why: `reason` is its tip, and what a screen reader hears.
 */
export function Switch({
  label,
  checked,
  onChange,
  disabled = false,
  reason,
  className,
  testId,
}: {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  /** Why it is disabled, in words. */
  reason?: string;
  className?: string;
  testId?: string;
}) {
  const reasonId = useId();
  const why = disabled ? reason : undefined;
  return (
    <>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        aria-disabled={disabled || undefined}
        aria-describedby={why ? reasonId : undefined}
        title={why}
        data-testid={testId}
        onClick={() => {
          if (!disabled) onChange(!checked);
        }}
        className={cn(
          'touch-target inline-flex h-[18px] w-8 shrink-0 items-center rounded-none border-0 p-[3px] transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40 focus-visible:ring-offset-2 focus-visible:ring-offset-background motion-reduce:transition-none',
          checked ? 'bg-primary' : 'bg-border',
          disabled ? 'cursor-not-allowed opacity-50' : 'cursor-pointer',
          className,
        )}
      >
        <span
          aria-hidden="true"
          className={cn(
            'h-3 w-3 transition-[margin] motion-reduce:transition-none',
            checked ? 'ms-3.5 bg-primary-foreground' : 'bg-muted-foreground',
          )}
        />
      </button>
      {why ? (
        <span id={reasonId} className="sr-only">
          {why}
        </span>
      ) : null}
    </>
  );
}
