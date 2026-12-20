import type { ReactNode } from 'react';
import { cn } from '@/lib/utils';

/**
 * The one-line status of a settings page ("Read all graphs: on.", "3 agents enabled."): there,
 * one line tall, from the first render, so a message comes and goes without moving what is below
 * it (#2067). `marker` names the message (`data-<marker>`) while there is one.
 */
export function StatusLine({
  children,
  marker,
  className,
}: {
  children?: ReactNode;
  /** The page's own name for its message, as a data attribute (`resource-notice`). */
  marker?: string;
  className?: string;
}) {
  const said = children !== undefined && children !== null && children !== false && children !== '';
  return (
    <p
      role="status"
      data-status-line=""
      {...(said && marker ? { [`data-${marker}`]: '' } : {})}
      className={cn('min-h-4 text-xs text-muted-foreground', className)}
    >
      {said ? children : null}
    </p>
  );
}
