'use client';

/**
 * The Overview tab, as Activity's: the frame (1–48 h, ‹ Now ›), its figures (requests, error
 * rate, p95, actors), its timeline by status class, then "Last requests | Most active actors".
 */
import { AlertTriangle, ArrowLeftRight, Timer, Users } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { useText, type Text } from '@/i18n/message';
import { EmptyState } from '@/components/ui/empty-state';
import { KpiCard } from '@/components/ui/kpi-card';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import type { Failure } from '@/app/settings/system/data/data-api';
import { MethodPill, StatusCode } from '@/app/settings/system/data/services/activity-log';
import { ActivityTimeline, FrameControls } from '@/components/activity/activity-overview';
import { framePeriod, type FrameWindow } from '@/components/activity/activity-model';
import { RequestsFailure } from './requests-failure';
import { actorLabel, formatDuration, formatRate, requestsTimeline } from './requests-model';
import type { RequestRow, RequestsSummary } from './requests-types';

/** How many requests "Last requests" lists, and how many actors "Most active actors". */
export const LAST_REQUESTS = 8;
export const TOP_ACTORS = 8;

export function RequestsFrameBar({
  window,
  offset,
  onFrame,
}: {
  window: FrameWindow;
  offset: number;
  onFrame: (patch: { window?: FrameWindow; offset?: number }) => void;
}) {
  const t = useTranslations('requests.overview');
  return (
    <div className="activity-frame-bar" role="toolbar" aria-label={t('frame')}>
      <FrameControls
        window={window}
        onWindow={(next) => onFrame({ window: next, offset: 0 })}
        offset={offset}
        onOffset={(next) => onFrame({ offset: next })}
      />
    </div>
  );
}

export function RequestsKpis({ summary, period: periodText }: { summary: RequestsSummary; period: Text }) {
  const t = useTranslations('requests.kpis');
  const tActivity = useTranslations('activity.kpis');
  const text = useText();
  const format = useFormatter();
  const period = text(periodText);
  return (
    <section className="activity-kpis requests-kpis" aria-label={tActivity('label')}>
      <KpiCard label={t('requests')} value={format.number(summary.total)} icon={ArrowLeftRight} hint={t('requestsHint', { period })} />
      <KpiCard
        label={t('errorRate')}
        value={formatRate(format, summary.error_rate)}
        icon={AlertTriangle}
        hint={t('errorRateHint', { errors: summary.errors, clientErrors: summary.client_errors })}
      />
      <KpiCard label={t('p95')} value={formatDuration(format, summary.p95_ms)} icon={Timer} hint={t('p95Hint', { period })} />
      <KpiCard label={t('actors')} value={format.number(summary.actors)} icon={Users} hint={t('actorsHint', { period })} />
    </section>
  );
}

export function LastRequests({
  rows,
  timeZone,
  onOpen,
}: {
  rows: RequestRow[] | null;
  timeZone?: string;
  onOpen: (row: RequestRow) => void;
}) {
  const t = useTranslations('requests.overview');
  return (
    <div className="activity-list" data-last-requests="">
      <h3 className="activity-list-title">{t('lastRequests')}</h3>
      {rows === null ? (
        <Loading />
      ) : rows.length ? (
        <ul>
          {rows.map((row) => (
            <li key={row.id}>
              <button type="button" className="activity-list-name activity-list-request" title={row.path ?? undefined} onClick={() => onOpen(row)}>
                <MethodPill method={row.method ?? undefined} />
                <span className="activity-path own-direction">{row.path ?? '—'}</span>
              </button>
              <span className="activity-list-meta">
                <StatusCode status={row.status ?? undefined} /> {actorLabel(row)}
              </span>
              <span className="activity-list-end">{absoluteTime(row.at, timeZone)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="activity-list-meta">{t('noRequest')}</p>
      )}
    </div>
  );
}

export function ActiveRequestActors({
  summary,
  timeZone,
  onOpen,
}: {
  summary: RequestsSummary;
  timeZone?: string;
  onOpen: (actor: string) => void;
}) {
  const t = useTranslations('requests.overview');
  const tActivity = useTranslations('activity.overview');
  const actors = summary.top_actors.slice(0, TOP_ACTORS);
  return (
    <div className="activity-list" data-active-actors="">
      <h3 className="activity-list-title">{tActivity('activeActors')}</h3>
      {actors.length ? (
        <ul>
          {actors.map((actor) => (
            <li key={actor.actor}>
              <button type="button" className="activity-list-name" title={actor.actor} onClick={() => onOpen(actor.actor)}>
                {actorLabel(actor)}
              </button>
              <span className="activity-list-meta">
                {t('actorRequests', { count: actor.count })}
                {actor.errors ? ` · ${t('actorFailed', { count: actor.errors })}` : ''}
              </span>
              <span className="activity-list-end">{absoluteTime(actor.last_at, timeZone)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="activity-list-meta">{t('noRequest')}</p>
      )}
    </div>
  );
}

export function RequestsOverview({
  summary,
  failure,
  last,
  window,
  offset,
  timeZone,
  onFrame,
  onOpenRequest,
  onOpenActor,
}: {
  summary: RequestsSummary | null;
  failure: Failure | null;
  last: RequestRow[] | null;
  window: FrameWindow;
  offset: number;
  timeZone?: string;
  onFrame: (patch: { window?: FrameWindow; offset?: number }) => void;
  onOpenRequest: (row: RequestRow) => void;
  onOpenActor: (actor: string) => void;
}) {
  const t = useTranslations('requests.overview');
  const tActivity = useTranslations('activity.overview');
  const text = useText();
  const period = framePeriod(window, offset);
  return (
    <div className="space-y-4" data-overview="">
      <RequestsFrameBar window={window} offset={offset} onFrame={onFrame} />
      {failure ? (
        <RequestsFailure failure={failure} window={window} onFrame={onFrame} />
      ) : summary === null ? (
        <Loading label={tActivity('reading')} />
      ) : (
        <>
          {summary.truncated ? (
            <Notice tone="warning">{t('truncated', { count: summary.total })}</Notice>
          ) : null}
          <RequestsKpis summary={summary} period={period} />
          {summary.total === 0 ? (
            <EmptyState framed title={t('emptyTitle', { period: text(period) })} description={t('emptyDescription')} />
          ) : (
            <ActivityTimeline
              summary={requestsTimeline(summary)}
              timeZone={timeZone}
              label={t('timeline')}
              legend={t('legend')}
              count={(n) => t('actorRequests', { count: n })}
            />
          )}
          <div className="activity-columns">
            <LastRequests rows={last} timeZone={timeZone} onOpen={onOpenRequest} />
            <ActiveRequestActors summary={summary} timeZone={timeZone} onOpen={onOpenActor} />
          </div>
        </>
      )}
    </div>
  );
}
