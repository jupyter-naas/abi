'use client';

/**
 * Settings › Activity: what happened on the platform, read from the event log (EventService).
 * One page in the pattern of Orchestrations, Datasets and Vectors: the tabs Overview · Events ·
 * Types in `?view=`, the page header with the number of event types, then the tab (the Graph is
 * a view of Events, #1920; an old `?view=graph` link opens Events on it). The filters (`type`,
 * `service`, `actor`, `workspace` and their `not_`, and `q`), the frame (`window`, `offset`)
 * and the open event (`event`) are in the URL too, so any state of the page is a link.
 *
 * Its scope is in the URL too: the platform's whole log, or, with the Administration filter of
 * its header (`?scope=admin`), the administration changes alone (#1875), read from routes the
 * server keeps to their types, with their own columns and views. Access › Audit was that view
 * until #1862: its address opens it here.
 */
import './activity.css';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import * as Tooltip from '@radix-ui/react-tooltip';
import { Activity, BarChart3, Layers, List, Lock, RefreshCw, ShieldCheck } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import type { Failure } from '@/app/settings/system/data/data-api';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { useOrgTimeZone } from '@/app/settings/system/orchestrations/time-zone';
import { systemTracePath } from '@/app/settings/system/system-tabs';
import { createTracesApi, type TracesApi } from '@/app/settings/system/traces/traces-api';
import { useAuthStore } from '@/stores/auth';
import { createActivityApi, type ActivityApi } from './activity-api';
import { ActivityEvents } from './activity-events';
import { noFacets, withFacet, type EventFacets } from './activity-facets';
import { streamEvents } from './activity-live';
import { LiveToggle, type LiveState } from './activity-live-ui';
import {
  ACTIVITY_TABS,
  activityLocation,
  activityQuery,
  frameBounds,
  typesBadge,
  type ActivityLocation,
  type ActivityView,
} from './activity-model';
import { ActivityOverview } from './activity-overview';
import { ActivityTypesDatabase } from './activity-types-database';
import type { ActivityScope, EventTypeRow } from './activity-types';
import { EventInspector } from './event-inspector';

const TAB_ICONS: Record<ActivityView, React.ReactNode> = {
  overview: <BarChart3 size={14} aria-hidden="true" />,
  events: <List size={14} aria-hidden="true" />,
  types: <Layers size={14} aria-hidden="true" />,
};

const TABS: TabItem<ActivityView>[] = ACTIVITY_TABS.map((tab) => ({ id: tab.id, label: tab.label, icon: TAB_ICONS[tab.id] }));

export const ACTIVITY_TITLE = 'Activity';

/** The event a page opens by IRI: among the rows held, else found by a search on its IRI. */
async function findEvent(api: ActivityApi, uri: string, held: PlatformEvent[]): Promise<PlatformEvent | null> {
  const known = held.find((event) => event._uri === uri);
  if (known) return known;
  const read = await api.events({ q: uri, limit: 5 });
  return read.ok ? (read.data.find((event) => event._uri === uri) ?? null) : null;
}

export interface ActivityDashboardProps {
  /** The API to read, whatever the scope (tests); else the scope's own (`createActivityApi`). */
  api?: ActivityApi;
  tracesApi?: TracesApi;
  /** Bumped by the page to read everything again. */
  nonce?: number;
}

/** What the page says when its log is not the caller's to read. */
const DENIED: Record<ActivityScope, { title: string; description: string }> = {
  platform: {
    title: 'The event log is not yours to read',
    description: "Reading the platform's activity takes a platform administrator.",
  },
  admin: {
    title: 'The administration changes are not yours to read',
    description: 'Reading the changes made to access and to the platform takes a platform administrator.',
  },
};

/** The page starts over for another person: nothing read for the last one is kept, and the
 *  answers still on their way to it are dropped. */
export function ActivityDashboard(props: ActivityDashboardProps) {
  const who = useAuthStore((s) => s.user?.id ?? null);
  return (
    <Tooltip.Provider>
      <ActivityDashboardBody key={who ?? 'anonymous'} {...props} />
    </Tooltip.Provider>
  );
}

function ActivityDashboardBody({ api: injected, tracesApi: injectedTraces, nonce: outerNonce = 0 }: ActivityDashboardProps) {
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const location = useMemo<ActivityLocation>(() => activityLocation(new URLSearchParams(params.toString())), [params]);
  const scope: ActivityScope = location.scope;
  const api = useMemo(() => injected ?? createActivityApi(scope), [injected, scope]);
  const tracesApi = useMemo(() => injectedTraces ?? createTracesApi(), [injectedTraces]);
  const timeZone = useOrgTimeZone();

  const [refreshed, setRefreshed] = useState(0);
  const nonce = outerNonce + refreshed;
  const [types, setTypes] = useState<EventTypeRow[] | null>(null);
  const [typesFailure, setTypesFailure] = useState<Failure | null>(null);
  const [rows, setRows] = useState<PlatformEvent[]>([]);
  const [opened, setOpened] = useState<PlatformEvent | null>(null);
  // Live / Paused: whether the events stored from now on arrive, one switch for the page (its
  // header's corner) over Overview and Events (any of its views); the tab shown reports its
  // stream's state. The page opens Paused: what it read stays still until Live is clicked.
  const [paused, setPaused] = useState(true);
  const [liveState, setLiveState] = useState<LiveState>({ state: 'paused' });
  const live = api.live ?? streamEvents;
  const refresh = useCallback(() => setRefreshed((n) => n + 1), []);

  const go = useCallback(
    (patch: Partial<ActivityLocation>) => {
      const query = activityQuery({ ...location, ...patch });
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
    [location, pathname, router],
  );
  // The Administration filter: the whole log, or its administration changes alone. The types
  // picked are the other part's, so they go; the event open too.
  const toggleAdmin = useCallback(
    () =>
      go({
        scope: scope === 'admin' ? 'platform' : 'admin',
        facets: { ...location.facets, type: { any: [], none: [] } },
        event: null,
      }),
    [go, scope, location.facets],
  );

  useEffect(() => {
    let live = true;
    void api.types().then((read) => {
      if (!live) return;
      if (read.ok) {
        setTypes(Array.isArray(read.data) ? read.data : []);
        setTypesFailure(null);
      } else {
        setTypesFailure(read);
        setTypes([]);
      }
    });
    return () => {
      live = false;
    };
  }, [api, nonce]);

  // The open event: the one clicked, or the URL's, read once.
  const eventUri = location.event;
  useEffect(() => {
    if (!eventUri) {
      setOpened(null);
      return;
    }
    if (opened?._uri === eventUri) return;
    let live = true;
    void findEvent(api, eventUri, rows).then((event) => {
      if (live) setOpened(event);
    });
    return () => {
      live = false;
    };
  }, [api, eventUri, opened, rows]);

  const openEvent = useCallback(
    (event: PlatformEvent) => {
      setOpened(event);
      go({ view: 'events', event: event._uri });
    },
    [go],
  );
  // A process clicked in a Graph view of Events: the inspector opens beside the graph.
  const pickEvent = useCallback((uri: string) => go({ event: uri }), [go]);
  // An old Graph tab link, its Graph view shown: the URL says Events now (the rest kept).
  const graphShown = useCallback(() => go({}), [go]);
  const closeEvent = useCallback(() => go({ event: null }), [go]);
  const openFacets = useCallback((facets: EventFacets) => go({ facets, event: null }), [go]);
  const openSearch = useCallback((q: string) => go({ q, event: null }), [go]);
  // The frame the Events tab offers its actors and workspaces from: the Overview's.
  const frame = useMemo(
    () => frameBounds(location.window, location.offset, Date.now()),
    // A refresh reads a frame that ends now again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [location.window, location.offset, nonce],
  );

  useEffect(() => {
    if (!eventUri) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') closeEvent();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [eventUri, closeEvent]);

  const meta = ACTIVITY_TABS.find((tab) => tab.id === location.view);
  const denied = typesFailure && (typesFailure.status === 401 || typesFailure.status === 403);
  const liveToggle =
    location.view === 'types' || denied ? null : (
      <LiveToggle
        live={liveState}
        paused={paused}
        onPaused={setPaused}
        onRetry={refresh}
        off={location.view === 'overview' && location.offset !== 0 ? 'Live follows the present: go back to now' : undefined}
      />
    );

  return (
    <div className="activity-root" data-activity-view={location.view} data-scope={scope}>
      <section className="activity-main">
        <Tabs items={TABS} value={location.view} onChange={(view) => go({ view, event: null })} label="Activity views" />
        <PageHeader
          leading={
            <span className="activity-head-icon" aria-hidden="true">
              <Activity size={18} />
            </span>
          }
          title={ACTIVITY_TITLE}
          badge={types && !typesFailure ? typesBadge(types.length) : undefined}
          description={meta?.description}
          actions={
            <div className="activity-head-actions" data-page-actions="">
              <Button
                variant={scope === 'admin' ? 'primary' : 'secondary'}
                size="sm"
                className="activity-scope-toggle"
                data-admin-filter=""
                aria-pressed={scope === 'admin'}
                title={
                  scope === 'admin'
                    ? 'Administration: only the changes made to access and to the platform. Click for every event.'
                    : 'Only the changes made to access and to the platform: who changed what, and how it ended'
                }
                onClick={toggleAdmin}
              >
                <ShieldCheck size={13} aria-hidden="true" />
                Administration
              </Button>
              {/* Refresh reads the frame and the list again (live adds to the Overview's figures,
                  Refresh recounts them) and tries live again when it was unavailable. */}
              <Button
                variant="secondary"
                size="icon"
                aria-label="Refresh"
                title="Refresh: read the frame and the events again"
                onClick={refresh}
              >
                <RefreshCw size={14} aria-hidden="true" />
              </Button>
              {liveToggle}
            </div>
          }
        />
        {denied ? (
          <EmptyState
            framed
            icon={<Lock size={22} strokeWidth={1.5} />}
            title={DENIED[scope].title}
            description={DENIED[scope].description}
          />
        ) : (
          <>
            {typesFailure ? <Notice tone="warning">The event types cannot be read: {typesFailure.reason}</Notice> : null}
            {location.view === 'overview' ? (
              <ActivityOverview
                key={scope}
                api={api}
                location={location}
                types={types ?? []}
                timeZone={timeZone}
                nonce={nonce}
                onLocation={go}
                onOpenEvent={openEvent}
                live={live}
                paused={paused}
                onLiveState={setLiveState}
                onOpenActor={(actor) =>
                  go({ view: 'events', facets: withFacet(location.facets, 'actor', [actor]), event: null })
                }
              />
            ) : location.view === 'events' ? (
              <ActivityEvents
                key={scope}
                api={api}
                scope={scope}
                types={types ?? []}
                facets={location.facets}
                q={location.q}
                frame={frame}
                timeZone={timeZone}
                nonce={nonce}
                onFacets={openFacets}
                onSearch={openSearch}
                onOpen={openEvent}
                focusUri={eventUri}
                onPick={pickEvent}
                graph={location.graph}
                onGraphShown={graphShown}
                onRows={setRows}
                live={live}
                paused={paused}
                onLiveState={setLiveState}
              />
            ) : (
              <ActivityTypesDatabase
                key={scope}
                scope={scope}
                types={types ?? []}
                timeZone={timeZone}
                onOpen={(uri) => go({ view: 'events', facets: withFacet(noFacets(), 'type', [uri]), q: '', event: null })}
              />
            )}
          </>
        )}
      </section>
      {location.view === 'events' && opened && opened._uri === eventUri ? (
        <EventInspector
          key={opened._uri}
          event={opened}
          events={rows}
          api={api}
          timeZone={timeZone}
          tracesApi={tracesApi}
          onClose={closeEvent}
          onOpenEvent={(uri) => go({ event: uri })}
          onOpenTrace={(traceId) => router.push(systemTracePath(traceId))}
        />
      ) : null}
    </div>
  );
}
