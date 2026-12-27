'use client';

import { useEffect, useId, useRef, type HTMLAttributes, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useTranslations } from 'next-intl';
import { X } from 'lucide-react';
import { cn } from '@/lib/utils';

const widths = {
  sm: 'max-w-sm',
  md: 'max-w-md',
  lg: 'max-w-2xl',
  xl: 'max-w-4xl',
  full: 'max-w-[calc(100vw-4rem)] h-[calc(100dvh-4rem)]',
} as const;

/**
 * Below 768 px (a phone) the dialog is a sheet: anchored at the bottom, full width, rounded
 * top, above the home indicator, no taller than the overlay (which ends above an on-screen
 * keyboard). `full` takes the whole screen of a phone held either way
 * up (`phone:`, the mobile shell's query), clear of the notch and the home indicator.
 * Tablets and desktops keep the centered card. `dvh`, not `vh`: the visible height moves
 * with the browser bars.
 */
const SHEET = 'max-md:max-w-none max-md:pb-[env(safe-area-inset-bottom)] max-md:animate-[kit-sheet-in_200ms_ease-out] motion-reduce:animate-none';
const BOTTOM_SHEET = 'max-md:max-h-[min(90dvh,100%)] max-md:rounded-t-xl max-md:border-x-0 max-md:border-b-0';
const FULL_SHEET =
  'phone:h-[100dvh] phone:max-w-none phone:border-0 phone:pt-[env(safe-area-inset-top)] phone:pb-[env(safe-area-inset-bottom)]';

export type DialogSize = keyof typeof widths;

/** Centred, or a panel along the right edge, full height (an inbox, a detail beside the page). */
export type DialogSide = 'center' | 'right';

/** Open dialogs, oldest first: only the topmost one answers the keyboard. */
const openDialogs: object[] = [];

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';

/**
 * The one dialog, in five widths, and a bottom sheet on a phone (`full`: the whole screen). Focus moves in (to `[data-autofocus]`, else the first
 * field or button) and back out on close, Tab stays inside (and brings back focus that
 * something else took), Escape closes (unless a field inside already used it), ⌘/Ctrl+Enter
 * submits when `onSubmit` is given. With dialogs stacked (a confirm over a dialog), only the
 * topmost one answers the keyboard. Escape is marked handled, and the panel carries
 * `data-state="open"`, so page-level Escape handlers (leaving Settings) leave it alone. While an action runs,
 * `dismissible={false}` keeps it open (no Escape, backdrop or close button). `side="right"`
 * opens it as a panel along the right edge, full height, at the size's width. `bare`: the
 * children are the whole panel and bring their own header and close (a full-screen viewer,
 * with `size="full"`); `title` still names the dialog. `flush`: the kit's header, and a body
 * without padding whose content lays itself out and scrolls itself (a searchable list under a
 * fixed search field). The overlay ends where the visible viewport does, so a sheet stays above
 * a phone's on-screen keyboard. Other attributes (`data-*`, `id`) go on the dialog element.
 */
export function Dialog({
  open = true,
  title,
  description,
  icon,
  tone = 'neutral',
  size = 'md',
  side = 'center',
  onClose,
  onSubmit,
  footer,
  children,
  className,
  dismissible = true,
  bare = false,
  flush = false,
  ...rest
}: Omit<HTMLAttributes<HTMLDivElement>, 'title' | 'onSubmit'> & {
  open?: boolean;
  title: ReactNode;
  description?: ReactNode;
  icon?: ReactNode;
  tone?: 'neutral' | 'danger';
  size?: DialogSize;
  side?: DialogSide;
  onClose: () => void;
  onSubmit?: () => void;
  /** Buttons, right-aligned; a leading hint can sit first (it takes the free space). */
  footer?: ReactNode;
  children?: ReactNode;
  className?: string;
  /** False while something runs that closing would interrupt. */
  dismissible?: boolean;
  /** No header, body padding or footer: the children draw the whole panel. */
  bare?: boolean;
  /** The body has no padding and does not scroll: the children lay out and scroll themselves. */
  flush?: boolean;
}) {
  const t = useTranslations('common');
  const panel = useRef<HTMLDivElement>(null);
  const overlay = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const close = useRef(dismissible ? onClose : () => undefined);
  const submit = useRef(onSubmit);
  close.current = dismissible ? onClose : () => undefined;
  submit.current = onSubmit;

  useEffect(() => {
    if (!open) return;
    const restore = document.activeElement as HTMLElement | null;
    const target =
      panel.current?.querySelector<HTMLElement>('[data-autofocus]') ??
      panel.current?.querySelector<HTMLElement>('input, textarea, select') ??
      panel.current?.querySelector<HTMLElement>('[data-dialog-body] button, footer button');
    (target ?? panel.current)?.focus();

    const token = {};
    openDialogs.push(token);

    const onKey = (event: KeyboardEvent) => {
      if (openDialogs[openDialogs.length - 1] !== token) return;
      if (event.key === 'Escape') {
        if (event.defaultPrevented) return;
        event.preventDefault();
        close.current();
      } else if (submit.current && (event.metaKey || event.ctrlKey) && event.key === 'Enter') {
        if (event.defaultPrevented) return;
        event.preventDefault();
        submit.current();
      } else if (event.key === 'Tab' && panel.current) {
        const focusable = panel.current.querySelectorAll<HTMLElement>(FOCUSABLE);
        if (!focusable.length) return;
        const first = focusable[0];
        const last = focusable[focusable.length - 1];
        if (!panel.current.contains(document.activeElement)) {
          // Focus was taken out of the dialog (a closing menu returning it to its trigger).
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        } else if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      openDialogs.splice(openDialogs.indexOf(token), 1);
      restore?.focus?.();
    };
  }, [open]);

  // `fixed` follows the layout viewport, which an on-screen keyboard does not shrink (iOS):
  // the overlay ends where the visible viewport does, so a sheet sits above the keyboard.
  useEffect(() => {
    const visible = window.visualViewport;
    const node = overlay.current;
    if (!open || !visible || !node) return;
    let last = '';
    const sync = () => {
      const bottom = `${Math.max(0, window.innerHeight - visible.height - visible.offsetTop)}px`;
      if (bottom === last) return;
      last = bottom;
      node.style.bottom = bottom;
    };
    sync();
    visible.addEventListener('resize', sync);
    visible.addEventListener('scroll', sync);
    return () => {
      visible.removeEventListener('resize', sync);
      visible.removeEventListener('scroll', sync);
    };
  }, [open]);

  if (!open || typeof document === 'undefined') return null;

  return createPortal(
    <div
      ref={overlay}
      className={cn(
        'fixed inset-0 z-[9999] flex',
        side === 'right'
          ? 'items-stretch justify-end'
          : 'items-center justify-center p-4 max-md:items-end max-md:p-0',
        side !== 'right' && size === 'full' && 'phone:p-0'
      )}
    >
      <div
        aria-hidden="true"
        onClick={() => close.current()}
        className="absolute inset-0 bg-black/50 backdrop-blur-sm animate-in fade-in duration-200"
      />
      <div
        {...rest}
        ref={panel}
        role="dialog"
        aria-modal="true"
        data-state="open"
        aria-label={rest['aria-label'] ?? (typeof title === 'string' ? title : undefined)}
        aria-labelledby={rest['aria-label'] || typeof title === 'string' || bare ? undefined : titleId}
        tabIndex={-1}
        className={cn(
          'relative z-10 flex max-h-full w-full flex-col border-border bg-background shadow-2xl outline-none',
          side === 'right'
            ? cn(
                'h-full border-l pb-[env(safe-area-inset-bottom,0px)] pt-[env(safe-area-inset-top,0px)]',
                size === 'full' ? 'max-w-[calc(100vw-4rem)]' : widths[size]
              )
            : cn(
                'border animate-in zoom-in-95 fade-in duration-200',
                widths[size],
                SHEET,
                size === 'full' ? FULL_SHEET : BOTTOM_SHEET
              ),
          className
        )}
      >
        {bare ? (
          children
        ) : (
          <>
            <header className="flex items-start gap-3 px-5 pb-3 pt-5">
              {icon ? (
                <span className={cn('mt-0.5 shrink-0', tone === 'danger' ? 'text-destructive' : 'text-muted-foreground')}>
                  {icon}
                </span>
              ) : null}
              <div className="min-w-0 flex-1">
                <h2 id={titleId} className="text-base font-semibold text-foreground">{title}</h2>
                {description ? <p className="mt-1 text-sm text-muted-foreground">{description}</p> : null}
              </div>
              <button
                type="button"
                aria-label={t('close')}
                data-action="close"
                disabled={!dismissible}
                onClick={onClose}
                className="touch-target -me-1 -mt-1 inline-flex h-8 w-8 shrink-0 items-center justify-center text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50"
              >
                <X size={16} />
              </button>
            </header>
            {children ? (
              <div
                data-dialog-body
                className={cn(
                  'min-h-0 flex-1 text-sm',
                  flush ? 'flex flex-col overflow-hidden' : 'space-y-3 overflow-auto px-5 pb-4'
                )}
              >
                {children}
              </div>
            ) : null}
            {footer ? (
              <footer className="flex items-center justify-end gap-2 border-t border-border px-5 py-3 max-md:flex-wrap [&>:first-child:not(button)]:me-auto">
                {footer}
              </footer>
            ) : null}
          </>
        )}
      </div>
    </div>,
    document.body
  );
}
