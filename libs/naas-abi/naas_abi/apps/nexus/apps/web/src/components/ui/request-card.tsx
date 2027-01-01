import { useId, type HTMLAttributes, type ReactNode } from 'react';
import { cn } from '@/lib/utils';
import { StateSign } from './state-sign';

const TONES = {
  need: 'bg-state-need-surface',
  fail: 'bg-state-fail-surface',
  wait: 'bg-muted',
} as const;

/** A command or a text that a request is about, as it is. It shows whole, unless `className` limits its height. */
export function CommandText({ className, ...rest }: HTMLAttributes<HTMLPreElement>) {
  return (
    <pre
      dir="ltr"
      {...rest}
      className={cn('whitespace-pre-wrap border border-border bg-card px-3 py-2 font-mono text-xs [overflow-wrap:anywhere]', className)}
    />
  );
}

/**
 * What waits for a person, in one box: what is asked (`title`), why (`reason`), the exact command or
 * text it is about (`command`), then the answers (`actions`, the main one first). `tone="fail"`: work
 * that stopped, with the way on. `tone="wait"`: it waits for another person, and has no `actions`.
 */
export function RequestCard({
  tone = 'need',
  title,
  reason,
  command,
  children,
  actions,
  className,
  ...rest
}: Omit<HTMLAttributes<HTMLElement>, 'title'> & {
  tone?: keyof typeof TONES;
  title: ReactNode;
  reason?: ReactNode;
  command?: string;
  children?: ReactNode;
  actions?: ReactNode;
}) {
  const id = useId();
  return (
    <section
      {...rest}
      aria-labelledby={id}
      data-tone={tone}
      className={cn('on-tint flex flex-col gap-3 p-4 text-sm text-foreground', TONES[tone], className)}
    >
      <div className="flex items-start gap-2">
        {tone === 'fail' ? <StateSign state="fail" className="mt-0.5" /> : null}
        <div className="min-w-0 flex-1">
          <h3 id={id} className="own-direction break-words text-sm font-semibold">{title}</h3>
          {reason ? <div className="own-direction mt-0.5 break-words text-foreground/75">{reason}</div> : null}
        </div>
      </div>
      {command ? (
        <CommandText className="max-h-48 overflow-auto">{command}</CommandText>
      ) : null}
      {children}
      {actions ? <div className="flex flex-wrap items-center gap-2 phone:[&>:is(a,button)]:min-h-11 phone:[&>:is(a,button)]:flex-1">{actions}</div> : null}
    </section>
  );
}
