'use client';

/**
 * The Events tab: the event log as a database (table and list views, saved per scope, with
 * filter, sort and grouping), newest first. Its filters (type, service, actor, workspace) and
 * its search are applied by the server, over the whole log, and kept in the URL; their choices
 * come from the frame's summary and the event types, not from the events loaded. Its sort and
 * grouping order the events loaded; older pages on demand. Live, the events stored from then on
 * that pass the filters arrive on top (`activity-live`); Paused, they wait. A row opens the
 * inspector.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Activity, List, ScrollText, Table2 } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { useDatabaseViews, type DatabaseViewsApi } from '@/components/database-view/use-database-views';
import { ViewBar, type ServerFilters, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { cn } from '@/lib/utils';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import type { Failure } from '@/app/settings/system/data/data-api';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { EVENTS_PAGE, type ActivityApi } from './activity-api';
import {
  EVENT_FILTER_KEYS,
  EVENT_VIEWS,
  EVENTS_SCHEMA,
  eventGroups,
  eventRecord,
  type EventKey,
  type EventRecord,
  type EventViewType,
} from './activity-events-database';
import {
  FACET_OPERATORS,
  facetChoices,
  facetsKey,
  facetsOfFilters,
  filtersOfFacets,
  hasFacets,
  type EventFacets,
} from './activity-facets';
import { mergeLive, newestSeq, type LiveStream } from './activity-live';
import { LiveToggle, useLiveEvents } from './activity-live-ui';
import type { ActivityScope, EventSummary, EventTypeRow } from './activity-types';

/** The lowest seq of the rows held: the next page is older than it. */
export function oldestSeq(rows: PlatformEvent[]): number | null {
  let min: number | null = null;
  for (const row of rows) {
    if (typeof row._seq === 'number' && (min === null || row._seq < min)) min = row._seq;
  }
  return min;
}

const VIEW_TYPES: ViewTypeDef<EventViewType>[] = [
  { type: 'table', label: 'Table', icon: Table2 },
  { type: 'list', label: 'List', icon: List },
];

function EventValue({ record, propertyKey, timeZone }: { record: EventRecord; propertyKey: EventKey; timeZone?: string }) {
  if (propertyKey === 'type') {
    return <span title={record.typeUri}>{record.type}</span>;
  }
  if (propertyKey === 'time') {
    return record.time ? <time dateTime={record.time}>{absoluteTime(record.time, timeZone)}</time> : <span className="text-muted-foreground">—</span>;
  }
  if (propertyKey === 'actor' && record.actor) {
    return <span title={record.actorId ?? undefined}>{record.actor}</span>;
  }
  if (propertyKey === 'workspace' && record.workspace) {
    return <span title={record.workspaceId ?? undefined}>{record.workspace}</span>;
  }
  const value = EVENTS_SCHEMA.propertyText(record, propertyKey);
  return <span className={cn(!value && 'text-muted-foreground', propertyKey === 'seq' && 'tabular-nums')}>{value || '—'}</span>;
}

export function ActivityEvents({
  api,
  scope,
  types,
  facets,
  q,
  frame,
  timeZone,
  nonce,
  onFacets,
  onSearch,
  onOpen,
  onRows,
  live,
  paused,
  onPaused,
  onRetry,
}: {
  api: ActivityApi;
  scope: ActivityScope;
  types: EventTypeRow[];
  /** The URL's filters: what the server narrows the log to. */
  facets: EventFacets;
  q: string;
  /** The page's frame: its summary offers the actors and workspaces to filter on. */
  frame: { since: string; until: string };
  timeZone?: string;
  nonce: number;
  onFacets: (facets: EventFacets) => void;
  onSearch: (q: string) => void;
  onOpen: (event: PlatformEvent) => void;
  /** The rows held, for the inspector (its graph draws them). */
  onRows: (rows: PlatformEvent[]) => void;
  live: LiveStream;
  paused: boolean;
  onPaused: (paused: boolean) => void;
  onRetry: () => void;
}) {
  const views = useDatabaseViews(scope, EVENT_VIEWS);
  const view = views.activeView;
  const [rows, setRows] = useState<PlatformEvent[] | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [more, setMore] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [search, setSearch] = useState(q);
  const [summary, setSummary] = useState<EventSummary | null>(null);

  useEffect(() => setSearch(q), [q]);

  // The search reaches the URL (and the server) once typing pauses.
  useEffect(() => {
    if (search === q) return;
    const timer = window.setTimeout(() => onSearch(search.trim()), 350);
    return () => window.clearTimeout(timer);
  }, [search, q, onSearch]);

  // The view's filters and the URL's are kept alike. A view picked (or the page opened on a
  // plain link) writes its filters to the URL; a link's filters (or Back) become the view's.
  const urlKey = facetsKey(facets);
  const viewFacets = useMemo(() => facetsOfFilters(view.filters), [view.filters]);
  const viewKey = facetsKey(viewFacets);
  const shownView = useRef<string | null>(null);
  const latest = useRef({ facets, viewFacets, urlKey, viewKey, onFacets, views });
  latest.current = { facets, viewFacets, urlKey, viewKey, onFacets, views };

  useEffect(() => {
    if (!views.hydrated) return;
    const now = latest.current;
    const before = shownView.current;
    shownView.current = view.id;
    if (before === view.id || now.urlKey === now.viewKey) return;
    if (before === null && hasFacets(now.facets)) {
      now.views.updateActiveView({ filters: filtersOfFacets(now.facets) });
    } else {
      now.onFacets(now.viewFacets);
    }
  }, [views.hydrated, view.id]);

  useEffect(() => {
    const now = latest.current;
    if (!now.views.hydrated || shownView.current === null || now.urlKey === now.viewKey) return;
    now.views.updateActiveView({ filters: filtersOfFacets(now.facets) });
  }, [urlKey]);

  // The bar's filters go to the URL as they change.
  const barApi = useMemo<DatabaseViewsApi<EventKey, EventViewType>>(
    () => ({
      ...views,
      updateActiveView: (patch) => {
        views.updateActiveView(patch);
        if (patch.filters) {
          const next = facetsOfFilters(patch.filters);
          if (facetsKey(next) !== urlKey) onFacets(next);
        }
      },
    }),
    [views, onFacets, urlKey],
  );

  useEffect(() => {
    let live = true;
    void api.summary({ since: frame.since, until: frame.until }).then((read) => {
      if (live) setSummary(read.ok ? read.data : null);
    });
    return () => {
      live = false;
    };
  }, [api, frame.since, frame.until, nonce]);

  useEffect(() => {
    let live = true;
    setRows(null);
    setFailure(null);
    void api.events({ facets, q, limit: EVENTS_PAGE }).then((read) => {
      if (!live) return;
      if (read.ok) {
        setRows(read.data);
        setMore(read.data.length >= EVENTS_PAGE);
      } else {
        setFailure(read);
        setRows([]);
      }
    });
    return () => {
      live = false;
    };
    // `facets` is read through its key: the same filters, the same read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, urlKey, q, nonce]);

  useEffect(() => {
    if (rows) onRows(rows);
  }, [rows, onRows]);

  const loadOlder = useCallback(async () => {
    if (!rows) return;
    setLoadingOlder(true);
    const read = await api.events({ facets, q, limit: EVENTS_PAGE, beforeSeq: oldestSeq(rows) });
    setLoadingOlder(false);
    if (!read.ok) {
      setFailure(read);
      return;
    }
    const held = new Set(rows.map((row) => row._uri));
    setRows([...rows, ...read.data.filter((row) => !held.has(row._uri))]);
    setMore(read.data.length >= EVENTS_PAGE);
  }, [api, rows, facets, q]);

  const onLive = useCallback((events: PlatformEvent[]) => setRows((current) => (current ? mergeLive(current, events) : current)), []);
  const liveState = useLiveEvents({
    stream: live,
    enabled: !paused && rows !== null && failure === null,
    query: { facets, q },
    queryKey: `${urlKey}|${q}|${nonce}`,
    afterSeq: newestSeq(rows ?? []),
    onEvents: onLive,
  });

  const records = useMemo(() => (rows ?? []).map(eventRecord), [rows]);
  const groups = useMemo(() => eventGroups(records, view), [records, view]);
  const serverFilters = useMemo<ServerFilters<EventKey>>(
    () => ({ properties: EVENT_FILTER_KEYS, operators: FACET_OPERATORS, choices: facetChoices(types, summary) }),
    [types, summary],
  );
  const narrowed = hasFacets(facets) || Boolean(q);

  return (
    <section className="activity-events-db" aria-label="Events" data-events="">
      <ViewBar
        api={barApi}
        schema={EVENTS_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={rows ? records.length : undefined}
        countLabel={(n) => `${n.toLocaleString('en-US')} ${n === 1 ? 'event' : 'events'}${more ? ' loaded' : ''}`}
        defaultFilterProperty="actor"
        defaultGroupBy="service"
        serverFilters={serverFilters}
        actions={<LiveToggle live={liveState} paused={paused} onPaused={onPaused} onRetry={onRetry} />}
        iconOnly
        singleRow
        flush
      />
      {failure ? <Notice tone="error">The event log cannot be read: {failure.reason}</Notice> : null}
      {rows === null || !views.hydrated ? (
        <Loading label="Reading the event log…" />
      ) : rows.length === 0 ? (
        failure ? null : (
          <EmptyState
            icon={<ScrollText size={22} strokeWidth={1.5} />}
            title={narrowed ? 'No event matches' : 'No event recorded yet'}
            description={narrowed ? 'Change the filters or the search.' : 'Events appear here as the platform records them.'}
          />
        )
      ) : (
        <>
          <DatabaseBody
            schema={EVENTS_SCHEMA}
            view={view}
            groups={groups}
            getId={(record) => record.uri}
            onOpen={(record) => onOpen(record.event)}
            renderCard={(record) => (
              <DataCard
                icon={Activity}
                title={record.type}
                titleHint={record.typeUri}
                badges={[<Badge key="service">{record.service}</Badge>]}
                facts={[
                  { id: 'time', label: 'Time', value: <EventValue record={record} propertyKey="time" timeZone={timeZone} /> },
                  { id: 'actor', label: 'Actor', value: record.actor ?? '—' },
                ]}
                onClick={() => onOpen(record.event)}
              />
            )}
            renderValue={(record, key) => <EventValue record={record} propertyKey={key} timeZone={timeZone} />}
            renderLeading={(record) => (
              <span
                className="activity-event-mark"
                data-event={record.uri}
                data-error={record.error ? '' : undefined}
                title={record.error ? 'An error' : undefined}
                aria-hidden="true"
              />
            )}
          />
          {more ? (
            <div className="activity-more">
              <Button variant="secondary" size="sm" disabled={loadingOlder} onClick={() => void loadOlder()}>
                {loadingOlder ? 'Loading…' : 'Load older'}
              </Button>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}
