'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';

export interface BarItem {
  key: string;
  label: string;
  value: number;
  sublabel?: string;
}

interface BarListProps {
  items: BarItem[];
  valueLabel?: (v: number) => string;
  className?: string;
  onItemClick?: (item: BarItem) => void;
  activeKey?: string | null;
  emptyText?: string;
}

export function BarList({
  items,
  valueLabel,
  className,
  onItemClick,
  activeKey,
  emptyText,
}: BarListProps) {
  const t = useTranslations('analytics.chart');
  const format = useFormatter();
  const value = valueLabel ?? ((v: number) => format.number(v));
  if (items.length === 0) {
    return <p className="py-8 text-center text-sm text-muted-foreground">{emptyText ?? t('noData')}</p>;
  }
  const max = Math.max(1, ...items.map((i) => i.value));

  return (
    <ul className={cn('space-y-0.5', className)}>
      {items.map((item) => {
        const pct = Math.max(2, (item.value / max) * 100);
        const interactive = !!onItemClick;
        const isActive = activeKey === item.key;
        return (
          <li
            key={item.key}
            className={cn(
              'group relative isolate flex items-center justify-between gap-3 px-3 py-2 text-sm',
              interactive && 'cursor-pointer transition-colors hover:bg-muted/50',
              isActive && 'ring-1 ring-inset ring-primary rounded',
            )}
            onClick={interactive ? () => onItemClick(item) : undefined}
          >
            <div
              aria-hidden
              className={cn(
                'absolute inset-y-1 start-1 -z-10 transition-all',
                isActive ? 'bg-primary/20' : 'bg-primary/10',
              )}
              style={{ width: `calc(${pct}% - 0.5rem)` }}
            />
            <div className="flex-1 min-w-0">
              <p className={cn('truncate font-medium', isActive ? 'text-primary' : 'text-foreground')}>
                {item.label}
              </p>
              {item.sublabel && (
                <p dir="auto" className="truncate text-xs text-muted-foreground own-direction">{item.sublabel}</p>
              )}
            </div>
            <span className={cn('text-sm tabular-nums', isActive ? 'text-primary font-semibold' : 'text-muted-foreground')}>
              {value(item.value)}
            </span>
          </li>
        );
      })}
    </ul>
  );
}
