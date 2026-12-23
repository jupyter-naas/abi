'use client';

/**
 * The Overview tab, as Orchestrations': the frame bar (type, 1–48 h, ‹ Now ›, Live / Paused),
 * the frame's figures, its timeline by service, then "Last events | Most active actors". Live,
 * a frame that ends now moves forward: the events stored from then on are counted in as they
 * arrive (`activity-live`), and the frame slides with the clock; nothing is read again.
 */
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { AlertTriangle, ChevronLeft, ChevronRight, Shapes, Users } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { useText, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Select } from '@/components/ui/input';
import { KpiCard } from '@/components/ui/kpi-card';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { Tabs } from '@/components/ui/tabs';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import type { Failure } from '@/app/settings/system/data/data-api';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import type { ActivityApi } from './activity-api';
import { noFacets, withFacet } from './activity-facets';
import { addToSummary, mergeLive, newestSeq, slideSummary, type LiveStream } from './activity-live';
import { useLiveEvents, type LiveState } from './activity-live-ui';
import {
  FRAME_WINDOWS,
  eventActor,
  eventTime,
  frameBounds,
  locationType,
  framePeriod,
  seriesIndex,
  timelineBars,
  timelineServices,
  typeLabel,
  type ActivityLocation,
  type FrameWindow,
  type TimelineSource,
} from './activity-model';
import type { EventSummary, EventTypeRow } from './activity-types';

/** How many events "Last events" lists. */
export const LAST_EVENTS = 8;

/** The frame's window (1–48 h) and ‹ Now ›: the Activity page's, and any page that reads a frame. */
export function FrameControls({
  window,
  onWindow,
  offset,
  onOffset,
}: {
  window: FrameWindow;
  onWindow: (window: FrameWindow) => void;
  offset: number;
  onOffset: (offset: number) => void;
}) {
  const t = useTranslations('activity.frame');
  return (
    <span className="activity-frame-controls">
      <Tabs
        variant="segmented"
        label={t('label')}
        value={window}
        onChange={onWindow}
        items={FRAME_WINDOWS.map((w) => ({ id: w.id, label: t('window', { hours: Number(w.id) }) }))}
      />
      {/* Back and forward move along the timeline, which keeps time left to right (#2241, D4). */}
      <span className="activity-frame-step" dir="ltr">
        <Button variant="secondary" size="icon" aria-label={t('back')} title={t('back')} onClick={() => onOffset(offset + 1)}>
          <ChevronLeft size={15} aria-hidden="true" />
        </Button>
        <Button variant="secondary" size="sm" aria-pressed={offset === 0} disabled={offset === 0} onClick={() => onOffset(0)}>
          {t('now')}
        </Button>
        <Button
          variant="secondary"
          size="icon"
          aria-label={t('forward')}
          title={t('forward')}
          disabled={offset === 0}
          onClick={() => onOffset(Math.max(0, offset - 1))}
        >
          <ChevronRight size={15} aria-hidden="true" />
        </Button>
      </span>
    </span>
  );
}

export function FrameBar({
  types,
  type,
  onType,
  window,
  onWindow,
  offset,
  onOffset,
  live,
}: {
  types: EventTypeRow[];
  type: string;
  onType: (type: string) => void;
  window: FrameWindow;
  onWindow: (window: FrameWindow) => void;
  offset: number;
  onOffset: (offset: number) => void;
  /** Live / Paused, for a frame that ends now. */
  live?: ReactNode;
}) {
  const t = useTranslations('activity.frame');
  return (
    <div className="activity-frame-bar" role="toolbar" aria-label={t('bar')}>
      <Select
        aria-label={t('type')}
        className="activity-type-select"
        value={type}
        onChange={(event) => onType(event.target.value)}
      >
        <option value="">{t('allTypes')}</option>
        {types.map((row) => (
          <option key={row.uri} value={row.uri}>
            {row.label}
          </option>
        ))}
      </Select>
      <FrameControls window={window} onWindow={onWindow} offset={offset} onOffset={onOffset} />
      {live}
    </div>
  );
}

export function ActivityKpis({ summary, period: periodText }: { summary: EventSummary; period: Text }) {
  const t = useTranslations('activity.kpis');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const period = text(periodText);
  return (
    <section className="activity-kpis" aria-label={t('label')}>
      <KpiCard label={tc('events')} value={format.number(summary.total)} icon={Shapes} hint={t('eventsHint', { period })} />
      <KpiCard label={t('actors')} value={format.number(summary.actors)} icon={Users} hint={t('actorsHint', { period })} />
      <KpiCard
        label={t('errors')}
        value={format.number(summary.errors)}
        icon={AlertTriangle}
        hint={summary.errors ? t('errorsHint', { period }) : t('noErrorsHint', { period })}
      />
    </section>
  );
}

export function ActivityTimeline({
  summary,
  timeZone,
  label,
  legend,
  count,
}: {
  summary: TimelineSource;
  timeZone?: string;
  /** What the timeline stacks, for its label and its legend's (default: by service). */
  label?: string;
  legend?: string;
  /** What a bar counts, "12 events" (default: events). */
  count?: (count: number) => string;
}) {
  const t = useTranslations('activity.timeline');
  const format = useFormatter();
  const counted = count ?? ((n: number) => t('events', { count: n }));
  const services = timelineServices(summary);
  const bars = timelineBars(summary);
  return (
    <section className="activity-timeline" aria-label={label ?? t('label')}>
      <div className="activity-timeline-bars" dir="ltr" data-timeline="">
        {bars.map((bar) => (
          <div
            key={bar.at}
            className="activity-timeline-bar"
            title={t('barTitle', { at: absoluteTime(bar.at, timeZone), count: counted(bar.total) })}
          >
            <div className="activity-timeline-stack" style={{ height: `${bar.height}%` }}>
              {bar.segments.map((segment) => (
                <span
                  key={segment.service}
                  className="activity-timeline-segment"
                  data-service={segment.service}
                  style={{
                    flexGrow: segment.count,
                    backgroundColor: `var(--activity-series-${seriesIndex(services, segment.service)})`,
                  }}
                />
              ))}
            </div>
          </div>
        ))}
      </div>
      <div className="activity-timeline-axis" dir="ltr">
        <span dir="auto">{absoluteTime(summary.since, timeZone)}</span>
        <span dir="auto">{absoluteTime(summary.until, timeZone)}</span>
      </div>
      {services.length > 0 ? (
        <ul className="activity-legend" aria-label={legend ?? t('legend')}>
          {summary.services.map((s) => (
            <li key={s.service}>
              <span
                className="activity-swatch"
                aria-hidden="true"
                style={{ backgroundColor: `var(--activity-series-${seriesIndex(services, s.service)})` }}
              />
              {s.service} · {format.number(s.count)}
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

export function LastEvents({
  events,
  timeZone,
  onOpen,
}: {
  events: PlatformEvent[] | null;
  timeZone?: string;
  onOpen: (event: PlatformEvent) => void;
}) {
  const t = useTranslations('activity.overview');
  return (
    <div className="activity-list" data-last-events="">
      <h3 className="activity-list-title">{t('lastEvents')}</h3>
      {events === null ? (
        <Loading />
      ) : events.length ? (
        <ul>
          {events.map((event) => (
            <li key={event._uri}>
              <button type="button" className="activity-list-name" onClick={() => onOpen(event)}>
                {typeLabel(event._class_uri)}
              </button>
              <span className="activity-list-meta">{eventActor(event) ?? ''}</span>
              <span className="activity-list-end">{absoluteTime(eventTime(event), timeZone)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="activity-list-meta">{t('noEvent')}</p>
      )}
    </div>
  );
}

export function ActiveActors({
  summary,
  timeZone,
  onOpen,
}: {
  summary: EventSummary;
  timeZone?: string;
  onOpen: (actor: string) => void;
}) {
  const t = useTranslations('activity.overview');
  return (
    <div className="activity-list" data-active-actors="">
      <h3 className="activity-list-title">{t('activeActors')}</h3>
      {summary.top_actors.length ? (
        <ul>
          {summary.top_actors.map((actor) => (
            <li key={actor.actor}>
              <button type="button" className="activity-list-name" title={actor.actor} onClick={() => onOpen(actor.actor)}>
                {actor.name ?? actor.actor}
              </button>
              <span className="activity-list-meta">
                {t('actorEvents', { count: actor.count })}
              </span>
              <span className="activity-list-end">{absoluteTime(actor.last_at, timeZone)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="activity-list-meta">{t('noActor')}</p>
      )}
    </div>
  );
}

export function ActivityOverview({
  api,
  location,
  types,
  timeZone,
  nonce,
  onLocation,
  onOpenEvent,
  onOpenActor,
  live,
  paused,
  onLiveState,
}: {
  api: ActivityApi;
  location: ActivityLocation;
  types: EventTypeRow[];
  timeZone?: string;
  nonce: number;
  onLocation: (patch: Partial<ActivityLocation>) => void;
  onOpenEvent: (event: PlatformEvent) => void;
  onOpenActor: (actor: string) => void;
  live: LiveStream;
  paused: boolean;
  /** What the stream does, for the page's Live. */
  onLiveState: (state: LiveState) => void;
}) {
  const t = useTranslations('activity.overview');
  const text = useText();
  const [summary, setSummary] = useState<EventSummary | null>(null);
  const [last, setLast] = useState<PlatformEvent[] | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const { window, offset } = location;
  const type = locationType(location);
  // Live only for a frame that ends now.
  const liveOn = !paused && offset === 0;

  const onEvents = useCallback((events: PlatformEvent[]) => {
    setSummary((current) => (current ? addToSummary(current, events) : current));
    setLast((current) => mergeLive(current ?? [], events, LAST_EVENTS));
  }, []);
  const liveState = useLiveEvents({
    stream: live,
    enabled: liveOn && summary !== null && last !== null,
    query: { facets: withFacet(noFacets(), 'type', type ? [type] : []) },
    queryKey: `${type}|${window}|${nonce}`,
    afterSeq: newestSeq(last ?? []),
    onEvents,
  });
  // The page's one Live (its header) shows this stream's state.
  useEffect(() => onLiveState(liveState), [liveState, onLiveState]);

  // Live, the frame follows the clock even when nothing happens.
  useEffect(() => {
    if (!liveOn) return;
    const timer = globalThis.setInterval(() => setSummary((current) => (current ? slideSummary(current, Date.now()) : current)), 30_000);
    return () => globalThis.clearInterval(timer);
  }, [liveOn]);

  useEffect(() => {
    let live = true;
    const { since, until } = frameBounds(window, offset, Date.now());
    setSummary(null);
    setLast(null);
    setFailure(null);
    void api.summary({ since, until, type }).then((read) => {
      if (!live) return;
      if (read.ok) setSummary(read.data);
      else setFailure(read);
    });
    void api.events({ since, until, type, limit: LAST_EVENTS }).then((read) => {
      if (live) setLast(read.ok ? read.data : []);
    });
    return () => {
      live = false;
    };
  }, [api, type, window, offset, nonce]);

  const period = framePeriod(window, offset);
  return (
    <div className="space-y-4" data-overview="">
      <FrameBar
        types={types}
        type={type}
        onType={(next) => onLocation({ facets: withFacet(location.facets, 'type', next ? [next] : []) })}
        window={window}
        onWindow={(next) => onLocation({ window: next, offset: 0 })}
        offset={offset}
        onOffset={(next) => onLocation({ offset: next })}
      />
      {failure ? (
        <Notice tone="error">{t('logFailed', { reason: failure.reason })}</Notice>
      ) : summary === null ? (
        <Loading label={t('reading')} />
      ) : (
        <>
          {summary.truncated ? (
            <Notice tone="warning">{t('truncated', { count: summary.total })}</Notice>
          ) : null}
          <ActivityKpis summary={summary} period={period} />
          {summary.total === 0 ? (
            <EmptyState framed title={t('emptyTitle', { period: text(period) })} description={t('emptyDescription')} />
          ) : (
            <ActivityTimeline summary={summary} timeZone={timeZone} />
          )}
          <div className="activity-columns">
            <LastEvents events={last} timeZone={timeZone} onOpen={onOpenEvent} />
            <ActiveActors summary={summary} timeZone={timeZone} onOpen={onOpenActor} />
          </div>
        </>
      )}
    </div>
  );
}
