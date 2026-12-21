'use client';

import { useMemo } from 'react';
import { Clock } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { ANALYTICS_PERIODS } from './scope';
import type { AnalyticsPeriod } from './types';

/** Today / Yesterday / This week / This month, as one segmented control, and the timezone they follow. */
export function PeriodControl({
  value,
  onChange,
  timeZone,
}: {
  value: AnalyticsPeriod;
  onChange: (period: AnalyticsPeriod) => void;
  timeZone: string;
}) {
  const t = useTranslations('analytics.periods');
  const periods = useMemo(() => ANALYTICS_PERIODS.map((p) => ({ id: p.id, label: t(p.id) })), [t]);
  return (
    <CalendarPeriodControl
      value={value}
      onChange={onChange}
      timeZone={timeZone}
      periods={periods}
    />
  );
}

export function CalendarPeriodControl<P extends string>({
  value,
  onChange,
  timeZone,
  periods,
}: {
  value: P;
  onChange: (period: P) => void;
  timeZone: string;
  periods: readonly { id: P; label: string }[];
}) {
  const t = useTranslations('analytics.periodControl');
  return (
    <div className="flex flex-wrap items-center gap-3">
      <div role="radiogroup" aria-label={t('label')} className="flex items-center border border-border bg-card">
        {periods.map((p) => {
          const active = p.id === value;
          return (
            <button
              key={p.id}
              type="button"
              role="radio"
              aria-checked={active}
              onClick={() => onChange(p.id)}
              className={cn(
                'h-9 border-r border-border px-3 text-sm font-medium transition-colors last:border-r-0',
                active
                  ? 'bg-primary text-primary-foreground'
                  : 'text-muted-foreground hover:bg-muted hover:text-foreground'
              )}
            >
              {p.label}
            </button>
          );
        })}
      </div>
      <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
        <Clock size={12} aria-hidden />
        {t('timeZone', { timeZone })}
      </span>
    </div>
  );
}
