'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { Archive, Forward } from 'lucide-react';
import { cn } from '@/lib/utils';
import { calendarDay, formatWeekRange, type TaskIteration, type TasksScope } from '@/lib/tasks';

export function IterationBar({
  scope,
  day,
  iteration,
  showArchived,
  canCarryOver,
  onToggleArchived,
  onCarryOver,
}: {
  scope: TasksScope;
  /** A day inside the shown iteration; null for Inbox and Backlog. */
  day: string | null;
  /** The scope's iteration; null until a task creates it. */
  iteration: TaskIteration | null;
  showArchived: boolean;
  canCarryOver: boolean;
  onToggleArchived: () => void;
  onCarryOver: () => void;
}) {
  const t = useTranslations('tasks.iterationBar');
  const tScopes = useTranslations('tasks.scopes');
  const format = useFormatter();
  return (
    <div className="tasks-iteration-bar">
      <div className="tasks-iteration-heading">
        <h2 className="tasks-iteration-title">{tScopes(scope)}</h2>
        <span className="tasks-iteration-range">
          {iteration
            ? t('range', {
                range: formatWeekRange(format, iteration.start_date, iteration.end_date),
                week: iteration.iso_week,
              })
            : day
              ? t('notPlanned', {
                  when: scope === 'last' ? 'ended' : 'starts',
                  day: format.dateTime(calendarDay(day), { month: 'short', day: 'numeric', timeZone: 'UTC' }),
                })
              : scope === 'inbox' || scope === 'backlog'
                ? t(`descriptions.${scope}`)
                : null}
        </span>
      </div>
      <div className="tasks-iteration-actions">
        {(scope === 'current' || scope === 'last') && (
          <button
            type="button"
            className="tasks-button"
            disabled={!canCarryOver}
            title={t('carryOverTitle')}
            onClick={onCarryOver}
          >
            <Forward size={13} /> {t('carryOver')}
          </button>
        )}
        <button
          type="button"
          className={cn('tasks-button', showArchived && 'tasks-button-active')}
          aria-pressed={showArchived}
          onClick={onToggleArchived}
        >
          <Archive size={13} /> {showArchived ? t('hideArchived') : t('showArchived')}
        </button>
      </div>
    </div>
  );
}
