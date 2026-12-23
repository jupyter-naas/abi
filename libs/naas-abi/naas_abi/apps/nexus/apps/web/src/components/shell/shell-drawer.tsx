'use client';

import { useEffect, useRef, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { escapeIsFree } from '@/lib/escape-key';
import { cn } from '@/lib/utils';
import { InShellDrawer } from './shell-panes';

/** A drawer and its dimmed backdrop: over the page, not part of it. */
export const SHELL_OVERLAY = '[data-shell-drawer], [data-shell-backdrop]';

/**
 * A side pane as a drawer over the content, in the tablet shell (#2101). It sits below the top
 * bar and beside the dock, which stay usable: not a modal `Dialog`. A tap on the dimmed content
 * closes it without acting on the page; so does Escape, unless a field, menu or dialog takes it.
 */
export function ShellDrawer({
  side,
  label,
  onClose,
  children,
}: {
  /** The side of the line it opens from: the dock's column at the start, the panes at the end. */
  side: 'start' | 'end';
  /** What the drawer holds, for assistive tech and its close control. */
  label: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const t = useTranslations('shell.drawer');
  const close = useRef(onClose);
  close.current = onClose;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (escapeIsFree(event)) close.current();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  return (
    <>
      <button
        type="button"
        tabIndex={-1}
        aria-label={t('closeNamed', { name: label })}
        onClick={onClose}
        data-shell-backdrop=""
        className="absolute inset-0 z-[100] cursor-default bg-black/20 animate-in fade-in duration-200 motion-reduce:animate-none"
      />
      <section
        aria-label={label}
        data-shell-drawer={side}
        className={cn(
          'absolute inset-y-0 z-[100] flex max-w-[calc(100%-3rem)] bg-background shadow-2xl',
          'animate-in duration-200 motion-reduce:animate-none',
          side === 'start'
            ? 'start-0 ltr:slide-in-from-left rtl:slide-in-from-right'
            : 'end-0 ltr:slide-in-from-right rtl:slide-in-from-left',
        )}
      >
        <InShellDrawer.Provider value>{children}</InShellDrawer.Provider>
      </section>
    </>
  );
}
