'use client';

import { useEffect, useRef, type ReactNode } from 'react';
import { cn } from '@/lib/utils';

/**
 * A side pane as a drawer over the content, in the tablet shell (#2101): the feature column
 * from the left, Activity and the Abi pane from the right. It lives in the shell's row, below
 * the top bar and right of the dock, so the dock and the bar's toggles stay in reach. A tap on
 * the dimmed content closes it without acting on the page, as Escape does (a dialog open over
 * it, or a field that used the key, keeps it). The shell closes it on navigation.
 */
export function ShellDrawer({
  side,
  label,
  onClose,
  children,
}: {
  side: 'left' | 'right';
  /** What the drawer holds, for assistive tech and its close control. */
  label: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const close = useRef(onClose);
  close.current = onClose;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (document.querySelector('[role="dialog"][aria-modal="true"]')) return;
      close.current();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  return (
    <>
      <button
        type="button"
        tabIndex={-1}
        aria-label={`Close ${label}`}
        onClick={onClose}
        className="absolute inset-0 z-[100] cursor-default bg-black/20 animate-in fade-in duration-200 motion-reduce:animate-none"
      />
      {/* Not a Dialog: no title bar and no focus trap, the dock and the top bar stay usable. */}
      <section
        aria-label={label}
        data-shell-drawer={side}
        className={cn(
          'absolute inset-y-0 z-[100] flex max-w-[calc(100%-3rem)] bg-background shadow-2xl',
          'animate-in duration-200 motion-reduce:animate-none',
          side === 'left' ? 'left-0 slide-in-from-left' : 'right-0 slide-in-from-right',
        )}
      >
        {children}
      </section>
    </>
  );
}
