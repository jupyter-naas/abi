'use client';

import { useSyncExternalStore } from 'react';
import { useTranslations } from 'next-intl';
import { AlertTriangle, CheckCircle2, Info, X } from 'lucide-react';
import { useText, type Text } from '@/i18n/message';
import { cn } from '@/lib/utils';

/**
 * Short confirmations and failures, bottom right, gone after a few seconds (failures stay
 * twice as long). One stack for the whole app: `<Toaster />` is mounted once in the root
 * layout, and any component calls `toast(...)`. Nothing to mount, no hook to thread.
 *
 * A toast may carry one `action` (a button: "Download"), which dismisses it once run, and
 * a `duration` of its own in milliseconds; `duration: 0` keeps it until it is dismissed
 * (something the person has to act on, such as a file ready to download).
 *
 * Texts are a message of the catalog (`msg('files.upload.failed')`), translated when the toast
 * shows, so a store raises one without a translator; or a text from outside, the API's, as is.
 */
export type ToastTone = 'success' | 'error' | 'info';

export interface ToastAction {
  label: Text;
  onClick: () => void;
}

export interface Toast {
  id: number;
  tone: ToastTone;
  title: Text;
  detail?: Text;
  action?: ToastAction;
  /** Milliseconds before it goes; 0 keeps it until dismissed. Default: 4.2 s, errors twice. */
  duration?: number;
}

const TIMEOUT_MS = 4200;
const MAX_VISIBLE = 4;

let toasts: Toast[] = [];
let nextId = 1;
const listeners = new Set<() => void>();

function emit(next: Toast[]) {
  toasts = next;
  listeners.forEach((listener) => listener());
}

export function dismissToast(id: number) {
  emit(toasts.filter((t) => t.id !== id));
}

/** How long a toast stays, in milliseconds; 0 for until it is dismissed. */
export function toastDuration(item: Pick<Toast, 'tone' | 'duration'>): number {
  if (item.duration !== undefined) return Math.max(0, item.duration);
  return item.tone === 'error' ? TIMEOUT_MS * 2 : TIMEOUT_MS;
}

/** The toasts shown now (tests, and callers that check before showing one again). */
export function currentToasts(): readonly Toast[] {
  return toasts;
}

/** Shows a toast and returns its id. */
export function toast(input: Omit<Toast, 'id' | 'tone'> & { tone?: ToastTone }): number {
  const id = nextId++;
  const item: Toast = { tone: 'info', ...input, id };
  emit([...toasts.slice(-(MAX_VISIBLE - 1)), item]);
  const duration = toastDuration(item);
  if (typeof window !== 'undefined' && duration > 0) {
    window.setTimeout(() => dismissToast(id), duration);
  }
  return id;
}

toast.success = (title: Text, detail?: Text) => toast({ tone: 'success', title, detail });
toast.error = (title: Text, detail?: Text) => toast({ tone: 'error', title, detail });

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const EMPTY: Toast[] = [];

/** The current toasts (for the Toaster, and for tests). */
export function useToastList(): Toast[] {
  return useSyncExternalStore(subscribe, () => toasts, () => EMPTY);
}

const icons = { success: CheckCircle2, error: AlertTriangle, info: Info } as const;
const iconTone = { success: 'text-primary', error: 'text-destructive', info: 'text-muted-foreground' } as const;

export function Toaster() {
  const list = useToastList();
  const t = useTranslations('ui.toast');
  const tc = useTranslations('common');
  const text = useText();
  return (
    <div
      role="region"
      aria-label={t('region')}
      aria-live="polite"
      className="pointer-events-none fixed bottom-4 right-4 z-[10000] flex w-[22rem] max-w-[calc(100vw-2rem)] flex-col gap-2"
    >
      {list.map((item) => {
        const Icon = icons[item.tone];
        return (
          <div
            key={item.id}
            role={item.tone === 'error' ? 'alert' : 'status'}
            data-tone={item.tone}
            className="pointer-events-auto flex items-start gap-3 border border-border bg-card p-3 text-card-foreground shadow-lg animate-in fade-in slide-in-from-bottom-2"
          >
            <Icon size={16} aria-hidden="true" className={cn('mt-0.5 shrink-0', iconTone[item.tone])} />
            <div className="min-w-0 flex-1">
              <p className="text-sm font-medium">{text(item.title)}</p>
              {item.detail ? <p className="mt-0.5 break-words text-xs text-muted-foreground">{text(item.detail)}</p> : null}
              {item.action ? (
                <button
                  type="button"
                  onClick={() => {
                    dismissToast(item.id);
                    item.action?.onClick();
                  }}
                  className="mt-2 text-xs font-medium text-primary underline-offset-2 hover:underline"
                >
                  {text(item.action.label)}
                </button>
              ) : null}
            </div>
            <button
              type="button"
              aria-label={tc('dismiss')}
              onClick={() => dismissToast(item.id)}
              className="shrink-0 text-muted-foreground hover:text-foreground"
            >
              <X size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
