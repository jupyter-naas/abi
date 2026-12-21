'use client';

/**
 * The Events tab: the event log as a database (table, list and graph views, saved per scope,
 * with filter, sort and grouping), newest first. Its filters (type, service, actor, workspace)
 * and its search are applied by the server, over the whole log, and kept in the URL; their
 * choices come from the frame's summary and the event types, not from the events loaded. Its
 * sort and grouping order the events loaded; older pages on demand. A Graph view draws them as
 * BFO processes (`activity-graph`). Live, the events stored from then on that pass the filters
 * arrive on top (`activity-live`); Paused, they wait. A row, or a process, opens the inspector.
 * Its scope says which log and which database (`eventsDatabase`): the whole log, or the
 * administration changes (the page's Administration filter: their own properties and views).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Activity, List, ScrollText, Share2, Table2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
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
  eventGroups,
  eventRecord,
  eventsDatabase,
  listsRows,
  type EventKey,
  type EventRecord,
  type EventsDatabase,
  type EventsText,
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
import { EventsGraph } from './activity-graph';
import { mergeLive, newestSeq, type LiveStream } from './activity-live';
import { useLiveEvents, type LiveState } from './activity-live-ui';
import type { ActivityScope, EventSummary, EventTypeRow } from './activity-types';

/** The lowest seq of the rows held: the next page is older than it. */
export function oldestSeq(rows: PlatformEvent[]): number | null {
  let min: number | null = null;
  for (const row of rows) {
    if (typeof row._seq === 'number' && (min === null || row._seq < min)) min = row._seq;
  }
  return min;
}

const VIEW_TYPE_ICONS: Record<EventViewType, ViewTypeDef<EventViewType>['icon']> = { table: Table2, list: List, graph: Share2 };

/** The Events database's words in the page's language (`activity.events.db`). */
export function useEventsText(): EventsText {
  const t = useTranslations('activity.events.db');
  return useMemo(
    () => ({
      property: (key) => t(`properties.${key}`),
      viewType: (type) => t(`viewTypes.${type}`),
      view: (name) => t(`views.${name}`),
    }),
    [t],
  );
}

/** The views that draw the events rather than list them. */
const DRAWN_TYPES: EventViewType[] = ['graph'];

function EventValue({
  record,
  propertyKey,
  schema,
  timeZone,
}: {
  record: EventRecord;
  propertyKey: EventKey;
  schema: EventsDatabase['schema'];
  timeZone?: string;
}) {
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
  const value = schema.propertyText(record, propertyKey);
  return (
    <span
      className={cn(
        !value && 'text-muted-foreground',
        propertyKey === 'seq' && 'tabular-nums',
        propertyKey === 'outcome' && record.error && 'text-destructive',
      )}
    >
      {value || '—'}
    </span>
  );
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
  focusUri = null,
  onPick,
  graph = false,
  onGraphShown,
  onRows,
  live,
  paused,
  onLiveState,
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
  /** The open event: a Graph view centres on it. */
  focusUri?: string | null;
  /** A process clicked in a Graph view, by IRI: the inspector opens beside the graph. */
  onPick: (uri: string) => void;
  /** An old Graph tab link (`?view=graph`): open on a Graph view. */
  graph?: boolean;
  /** The Graph view such a link asked for is shown: the URL can say `view=events`. */
  onGraphShown?: () => void;
  /** The rows held, for the inspector (its graph draws them). */
  onRows: (rows: PlatformEvent[]) => void;
  live: LiveStream;
  paused: boolean;
  /** What the stream does, for the page's Live. */
  onLiveState: (state: LiveState) => void;
}) {
  const t = useTranslations('activity.events');
  const tc = useTranslations('common');
  const text = useEventsText();
  const database = useMemo(() => eventsDatabase(scope, text), [scope, text]);
  const viewTypes = useMemo<ViewTypeDef<EventViewType>[]>(
    () => (['table', 'list', 'graph'] as const).map((type) => ({ type, label: text.viewType(type), icon: VIEW_TYPE_ICONS[type] })),
    [text],
  );
  const { schema } = database;
  const views = useDatabaseViews(scope, database.views);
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

  // The URL says what is shown. A view picked (or the page opened on a plain link) writes its
  // filters to the URL. A link's filters (or Back's) narrow this visit only: the bar shows them
  // as the view's current, unsaved state, and the saved view keeps its own. A saved view's
  // filters change only when they are edited in its bar. An old Graph tab link opens on a
  // Graph view (added if the person removed theirs) before any of this, as if it were the
  // saved one: its filters narrow the visit as any link's.
  const urlKey = facetsKey(facets);
  const viewFacets = useMemo(() => facetsOfFilters(view.filters), [view.filters]);
  const viewKey = facetsKey(viewFacets);
  const shown = useMemo(
    () => (urlKey === viewKey ? view : { ...view, filters: filtersOfFacets(facets) }),
    // `facets` is read through its key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [view, urlKey, viewKey],
  );
  const shownView = useRef<string | null>(null);
  const latest = useRef({ facets, viewFacets, urlKey, viewKey, onFacets, graph, onGraphShown, views });
  latest.current = { facets, viewFacets, urlKey, viewKey, onFacets, graph, onGraphShown, views };

  useEffect(() => {
    if (!views.hydrated) return;
    const now = latest.current;
    const before = shownView.current;
    const legacyGraph = before === null && now.graph;
    if (legacyGraph && now.views.activeView.type !== 'graph') {
      const saved = now.views.views.find((v) => v.type === 'graph');
      if (saved) now.views.selectView(saved.id);
      else now.views.addView('graph');
      return;
    }
    shownView.current = view.id;
    // Opened on a link with filters: they hold for this visit, the view is left as saved.
    if (before === view.id || now.urlKey === now.viewKey || (before === null && hasFacets(now.facets))) {
      if (legacyGraph) now.onGraphShown?.();
      return;
    }
    now.onFacets(now.viewFacets);
  }, [views.hydrated, view.id]);

  // The bar edits the view (saved) and its filters go to the URL as they change.
  const barApi = useMemo<DatabaseViewsApi<EventKey, EventViewType>>(
    () => ({
      ...views,
      activeView: shown,
      updateActiveView: (patch) => {
        views.updateActiveView(patch);
        if (patch.filters) {
          const next = facetsOfFilters(patch.filters);
          if (facetsKey(next) !== urlKey) onFacets(next);
        }
      },
    }),
    [views, shown, onFacets, urlKey],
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
  // The page's one Live (its header) shows this stream's state.
  useEffect(() => onLiveState(liveState), [liveState, onLiveState]);

  // A type as the API names it ("Other change" among the administration changes).
  const labels = useMemo(() => new Map(types.map((type) => [type.uri, type.label])), [types]);
  const records = useMemo(() => (rows ?? []).map((row) => eventRecord(row, labels)), [rows, labels]);
  const groups = useMemo(() => eventGroups(records, shown, schema), [records, shown, schema]);
  const serverFilters = useMemo<ServerFilters<EventKey>>(
    () => ({ properties: EVENT_FILTER_KEYS, operators: FACET_OPERATORS, choices: facetChoices(types, summary) }),
    [types, summary],
  );
  const narrowed = hasFacets(facets) || Boolean(q);

  return (
    <section className="activity-events-db" aria-label={tc('events')} data-events="">
      <ViewBar
        api={barApi}
        schema={schema}
        viewTypes={viewTypes}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={rows ? records.length : undefined}
        countLabel={(n) => t('count', { scope, count: n, loaded: more ? 'true' : 'false' })}
        defaultFilterProperty="actor"
        defaultGroupBy="service"
        drawnTypes={DRAWN_TYPES}
        serverFilters={serverFilters}
        iconOnly
        singleRow
        flush
      />
      {failure ? <Notice tone="error">{t('failed', { reason: failure.reason })}</Notice> : null}
      {rows === null || !views.hydrated ? (
        <Loading label={t('reading')} />
      ) : rows.length === 0 ? (
        failure ? null : (
          <EmptyState
            icon={<ScrollText size={22} strokeWidth={1.5} />}
            title={narrowed ? t('noMatch', { scope }) : t(`empty.${scope}.title`)}
            description={narrowed ? t('noMatchDescription') : t(`empty.${scope}.description`)}
          />
        )
      ) : (
        <>
          {!listsRows(shown) ? (
            <EventsGraph rows={rows} focusUri={focusUri} onPick={onPick} />
          ) : (
            <DatabaseBody
              schema={schema}
              view={shown}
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
                    {
                      id: 'time',
                      label: text.property('time'),
                      value: <EventValue record={record} propertyKey="time" schema={schema} timeZone={timeZone} />,
                    },
                    { id: 'actor', label: text.property('actor'), value: record.actor ?? '—' },
                  ]}
                  onClick={() => onOpen(record.event)}
                />
              )}
              renderValue={(record, key) => <EventValue record={record} propertyKey={key} schema={schema} timeZone={timeZone} />}
              renderLeading={(record) => (
                <span
                  className="activity-event-mark"
                  data-event={record.uri}
                  data-error={record.error ? '' : undefined}
                  title={record.error ? t('anError') : undefined}
                  aria-hidden="true"
                />
              )}
            />
          )}
          {more ? (
            <div className="activity-more">
              <Button variant="secondary" size="sm" disabled={loadingOlder} onClick={() => void loadOlder()}>
                {loadingOlder ? tc('loading') : t('loadOlder')}
              </Button>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}
