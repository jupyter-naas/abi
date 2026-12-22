import type { ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { RefreshCw } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Button } from './button';

const tones = {
  info: 'border-border bg-muted/50 text-muted-foreground',
  success: 'border-primary/30 bg-primary/10 text-primary',
  warning: 'border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-400',
  error: 'border-destructive/30 bg-destructive/10 text-destructive',
} as const;

export type NoticeTone = keyof typeof tones;

/**
 * An inline status line: a save confirmation, a load error, a warning. Errors are announced.
 * `action` sits at its right: "Try again" on a read that failed (#2064).
 */
export function Notice({
  tone = 'info',
  icon,
  action,
  children,
  className,
}: {
  tone?: NoticeTone;
  icon?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div
      role={tone === 'error' ? 'alert' : 'status'}
      className={cn('flex items-start gap-2 border px-3 py-2 text-sm', tones[tone], className)}
    >
      {icon ? <span className="mt-0.5 shrink-0">{icon}</span> : null}
      <div className="min-w-0 flex-1">{children}</div>
      {action ? <div className="-my-1 shrink-0">{action}</div> : null}
    </div>
  );
}

/** A read that failed (#2064): what went wrong, and Try again. Shown instead of an empty list. */
export function LoadError({
  children,
  onRetry,
  className,
}: {
  children: ReactNode;
  onRetry: () => void;
  className?: string;
}) {
  const t = useTranslations('common');
  return (
    <Notice
      tone="error"
      className={className}
      action={
        <Button size="sm" variant="secondary" onClick={onRetry} data-action="retry">
          <RefreshCw size={14} aria-hidden="true" /> {t('tryAgain')}
        </Button>
      }
    >
      {children}
    </Notice>
  );
}
