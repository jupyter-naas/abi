'use client';

/** What happened to the task and who did it, newest first. The latest lines show; the older ones fold away. */
import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { dateTime, formatter } from '@/i18n/format';
import { Button } from '@/components/ui/button';
import { timeAgo } from '@/lib/notifications/inbox-model';
import { authorLabel, historyInOrder, historyText } from '@/lib/work/task-panel';
import type { PanelState } from './panel-state';

/** The lines shown before "Show earlier". */
export const HISTORY_SHOWN = 8;

export function TaskHistory({ panel }: { panel: PanelState }) {
  const t = useTranslations('work.history');
  const [all, setAll] = useState(false);
  const events = historyInOrder(panel.detail.history);
  const shown = all ? events : events.slice(0, HISTORY_SHOWN);
  return (
    <section className="work-panel-section" aria-labelledby="work-panel-history">
      <h2 id="work-panel-history" className="work-panel-section-title">
        {t('title')}
      </h2>
      {events.length === 0 ? (
        <p className="work-panel-none">{t('none')}</p>
      ) : (
        <ol className="work-panel-history" aria-label={t('title')}>
          {shown.map((event) => (
            <li key={event.id} className="work-panel-history-line" data-testid="work-history-line">
              <span>
                {t.rich('line', {
                  author: authorLabel(event, panel.definition),
                  what: historyText(event, panel.definition),
                  who: (chunks) => <span className="work-panel-history-who">{chunks}</span>,
                })}
              </span>
              <time dateTime={event.at} title={dateTime(formatter(), event.at)}>
                {timeAgo(event.at)}
              </time>
            </li>
          ))}
        </ol>
      )}
      {events.length > shown.length && (
        <Button size="sm" variant="ghost" onClick={() => setAll(true)}>
          {t('earlier', { count: events.length - shown.length })}
        </Button>
      )}
    </section>
  );
}
