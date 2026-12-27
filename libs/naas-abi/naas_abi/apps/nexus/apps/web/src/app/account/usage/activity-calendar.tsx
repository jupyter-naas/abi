'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { useText } from '@/i18n/message';
import { activityLevel, calendarLayout, dayTooltip, weekdayLabels, type UsageDay } from './calendar';
import './usage.css';

const LEVELS = ['bg-muted', 'bg-primary/25', 'bg-primary/50', 'bg-primary/75', 'bg-primary'];

export function ActivityCalendar({ days, periodStart }: { days: UsageDay[]; periodStart: string }) {
  const t = useTranslations('account.usage.calendar');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const { columns, cells, months } = calendarLayout(days, format);
  const maximum = Math.max(0, ...days.map((day) => day.events));
  return (
    <div className="usage-calendar-scroll" tabIndex={0} aria-label={t('label')}>
      <div className="usage-calendar-content">
        <div className="usage-calendar" style={{ gridTemplateColumns: `32px repeat(${columns}, 12px)` }}>
          {months.map(({ column, label }) => (
            <span className="usage-calendar-month" key={column} style={{ gridColumn: `${column + 2} / span 3`, gridRow: 1 }}>
              {label}
            </span>
          ))}
          {weekdayLabels(format).map(([row, label]) => (
            <span className="usage-calendar-day" key={label} style={{ gridColumn: 1, gridRow: Number(row) + 2 }}>
              {label}
            </span>
          ))}
          {cells.map((day) => {
            const tooltip = text(dayTooltip(day, format));
            return (
              <span
                key={day.date}
                className={`usage-calendar-cell ${LEVELS[activityLevel(day.events, maximum)]}`}
                data-in-period={day.date >= periodStart}
                style={{ gridColumn: day.column + 2, gridRow: day.row + 2 }}
                role="img"
                aria-label={tooltip}
                title={tooltip}
              />
            );
          })}
        </div>
        <div className="usage-calendar-legend text-xs text-muted-foreground" aria-label={t('intensity')}>
          {t('less')}
          {LEVELS.map((level) => <span key={level} className={`usage-calendar-cell ${level}`} aria-hidden />)}
          {tc('more')}
        </div>
      </div>
    </div>
  );
}
