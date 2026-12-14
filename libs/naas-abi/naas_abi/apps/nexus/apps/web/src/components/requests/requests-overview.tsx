'use client';

/**
 * The Overview tab, as Activity's: the frame (1–48 h, ‹ Now ›), its figures (requests, error
 * rate, p95, actors), its timeline by status class, then "Last requests | Most active actors".
 */
import { AlertTriangle, ArrowLeftRight, Timer, Users } from 'lucide-react';
import { EmptyState } from '@/components/ui/empty-state';
import { KpiCard } from '@/components/ui/kpi-card';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import type { Failure } from '@/app/settings/system/data/data-api';
import { MethodPill, StatusCode } from '@/app/settings/system/data/services/activity-log';
import { ActivityTimeline, FrameControls } from '@/components/activity/activity-overview';
import { framePeriod, type FrameWindow } from '@/components/activity/activity-model';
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
  return (
    <div className="activity-frame-bar" role="toolbar" aria-label="Requests frame">
      <FrameControls
        window={window}
        onWindow={(next) => onFrame({ window: next, offset: 0 })}
        offset={offset}
        onOffset={(next) => onFrame({ offset: next })}
      />
    </div>
  );
}

export function RequestsKpis({ summary, period }: { summary: RequestsSummary; period: string }) {
  return (
    <section className="activity-kpis requests-kpis" aria-label="Figures">
      <KpiCard label="Requests" value={summary.total.toLocaleString('en-US')} icon={ArrowLeftRight} hint={`Served ${period}`} />
      <KpiCard
        label="Error rate"
        value={formatRate(summary.error_rate)}
        icon={AlertTriangle}
        hint={`${summary.errors.toLocaleString('en-US')} server errors (5xx), ${summary.client_errors.toLocaleString('en-US')} refused or not found (4xx)`}
      />
      <KpiCard label="p95" value={formatDuration(summary.p95_ms)} icon={Timer} hint={`95 % of the requests ${period} took less`} />
      <KpiCard label="Actors" value={summary.actors.toLocaleString('en-US')} icon={Users} hint={`Users and services that called ${period}`} />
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
  return (
    <div className="activity-list" data-last-requests="">
      <h3 className="activity-list-title">Last requests</h3>
      {rows === null ? (
        <Loading />
      ) : rows.length ? (
        <ul>
          {rows.map((row) => (
            <li key={row.id}>
              <button type="button" className="activity-list-name" title={row.path ?? undefined} onClick={() => onOpen(row)}>
                <MethodPill method={row.method ?? undefined} /> {row.path ?? '—'}
              </button>
              <span className="activity-list-meta">
                <StatusCode status={row.status ?? undefined} /> {actorLabel(row)}
              </span>
              <span className="activity-list-end">{absoluteTime(row.at, timeZone)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="activity-list-meta">No request in this frame.</p>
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
  const actors = summary.top_actors.slice(0, TOP_ACTORS);
  return (
    <div className="activity-list" data-active-actors="">
      <h3 className="activity-list-title">Most active actors</h3>
      {actors.length ? (
        <ul>
          {actors.map((actor) => (
            <li key={actor.actor}>
              <button type="button" className="activity-list-name" title={actor.actor} onClick={() => onOpen(actor.actor)}>
                {actorLabel(actor)}
              </button>
              <span className="activity-list-meta">
                {actor.count.toLocaleString('en-US')} {actor.count === 1 ? 'request' : 'requests'}
                {actor.errors ? ` · ${actor.errors.toLocaleString('en-US')} failed` : ''}
              </span>
              <span className="activity-list-end">{absoluteTime(actor.last_at, timeZone)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="activity-list-meta">No request in this frame.</p>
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
  const period = framePeriod(window, offset);
  return (
    <div className="space-y-4" data-overview="">
      <RequestsFrameBar window={window} offset={offset} onFrame={onFrame} />
      {failure ? (
        <Notice tone="error">The request log cannot be read: {failure.reason}</Notice>
      ) : summary === null ? (
        <Loading label="Reading the frame…" />
      ) : (
        <>
          {summary.truncated ? (
            <Notice tone="warning">
              This frame holds more requests than one summary reads: the figures are of its first{' '}
              {summary.total.toLocaleString('en-US')}. Pick a shorter frame.
            </Notice>
          ) : null}
          <RequestsKpis summary={summary} period={period} />
          {summary.total === 0 ? (
            <EmptyState framed title={`No request ${period}`} description="Pick another frame." />
          ) : (
            <ActivityTimeline
              summary={requestsTimeline(summary)}
              timeZone={timeZone}
              label="Timeline by status"
              legend="Status classes"
              unit={['request', 'requests']}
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
