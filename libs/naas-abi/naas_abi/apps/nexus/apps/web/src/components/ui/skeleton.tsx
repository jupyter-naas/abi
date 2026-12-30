import type { ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';

/** One grey bar in the place of a text or a picture that is on its way. Still with reduced motion. */
export function Skeleton({ className }: { className?: string }) {
  return <span aria-hidden="true" className={cn('block h-3 animate-pulse bg-muted motion-reduce:animate-none', className)} />;
}

/**
 * A page or a pane that loads, drawn in the shape of what comes, so nothing jumps. The bars mean
 * nothing to a screen reader: it hears `label` once.
 */
export function SkeletonGroup({ label, children, className }: { label?: string; children: ReactNode; className?: string }) {
  const t = useTranslations('common');
  return (
    <div role="status" aria-busy="true" className={className}>
      <span className="sr-only">{label ?? t('loading')}</span>
      <div aria-hidden="true" className="contents">{children}</div>
    </div>
  );
}
