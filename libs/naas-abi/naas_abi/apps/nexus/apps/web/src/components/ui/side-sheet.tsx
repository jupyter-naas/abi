'use client';

import type { ReactNode, Ref } from 'react';
import { cn } from '@/lib/utils';

/**
 * A detail beside the page: it takes its own width, and the page keeps the rest, so nothing is
 * covered and the page stays usable (it is no dialog, and traps no focus). On a phone it takes the
 * whole page. The owner closes it, and gives the focus back to what opened it.
 */
export function SideSheet({
  label,
  children,
  footer,
  className,
  ref,
  testId,
  onFieldEscape,
}: {
  label: string;
  children: ReactNode;
  /** Actions that stay in sight under the scrolling part. */
  footer?: ReactNode;
  className?: string;
  ref?: Ref<HTMLElement>;
  testId?: string;
  /** Escape in one of its fields, where no key of the page acts. */
  onFieldEscape?: () => void;
}) {
  return (
    <aside
      ref={ref}
      aria-label={label}
      tabIndex={-1}
      data-testid={testId}
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || event.nativeEvent.isComposing) return;
        if ((event.target as Element).matches('input, textarea, select') && event.currentTarget.contains(event.target as Node)) onFieldEscape?.();
      }}
      className={cn(
        'my-3 me-3 flex w-[min(556px,46%)] shrink-0 flex-col overflow-hidden border border-border bg-background shadow-sm outline-none focus-visible:ring-0',
        'phone:fixed phone:inset-0 phone:z-40 phone:m-0 phone:w-full phone:border-0 phone:shadow-none',
        className,
      )}
    >
      <div className="flex min-h-0 flex-1 flex-col">{children}</div>
      {footer}
    </aside>
  );
}
