'use client';

/**
 * Settings › Activity › Requests (#1873): who called the API, read from the activity log's
 * HTTP requests (what the Activity log page browsed actor by actor). One page in the pattern of
 * Activity: the tabs Overview · Requests · Actors in `?view=`, the page header with the number of
 * requests of the frame, then the tab. The frame (`window`, `offset`), the actor and search and
 * the open request (`request`) are in the URL too, so any state of the page is a link.
 *
 * `scope` and `api` are props from the start (#1877): the platform's whole log today.
 *
 * As Activity (#1916): one header, Refresh (an icon) then the page's one Live / Paused,
 * right-most. Overview and Requests report their stream's state to it; Actors has none, and a
 * frame that does not end now says live follows the present.
 */
import '@/components/activity/activity.css';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import * as Tooltip from '@radix-ui/react-tooltip';
import { ArrowLeftRight, BarChart3, List, Lock, RefreshCw, Users } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { PageHeader } from '@/components/ui/page-header';
import { Loading } from '@/components/ui/spinner';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import type { Failure } from '@/app/settings/system/data/data-api';
import { useOrgTimeZone } from '@/app/settings/system/orchestrations/time-zone';
import { systemTracePath } from '@/app/settings/system/system-tabs';
import { createTracesApi, type TracesApi } from '@/app/settings/system/traces/traces-api';
import { LiveToggle, useLiveStream, type LiveState } from '@/components/activity/activity-live-ui';
import { frameBounds } from '@/components/activity/activity-model';
import { useAuthStore } from '@/stores/auth';
import { createRequestsApi, type RequestsApi } from './requests-api';
import { RequestInspector } from './request-inspector';
import { addRequestsToSummary, mergeLiveRequests, newestAt, streamRequests } from './requests-live';
import { RequestsActorsDatabase } from './requests-actors-database';
import { RequestsFailure } from './requests-failure';
import {
  REQUESTS_TABS,
  requestActor,
  requestsLocation,
  requestsQuery,
  type RequestsLocation,
  type RequestsView,
} from './requests-model';
import { LAST_REQUESTS, RequestsOverview } from './requests-overview';
import { RequestsTable } from './requests-table';
import type { RequestRow, RequestsScope, RequestsSummary } from './requests-types';

const TAB_ICONS: Record<RequestsView, React.ReactNode> = {
  overview: <BarChart3 size={14} aria-hidden="true" />,
  requests: <List size={14} aria-hidden="true" />,
  actors: <Users size={14} aria-hidden="true" />,
};

/** How many of an actor's requests a link to one of them is looked for in. */
const FIND_SCAN = 500;

export interface RequestsDashboardProps {
  scope?: RequestsScope;
  api?: RequestsApi;
  tracesApi?: TracesApi;
  /** Bumped by the page to read everything again. */
  nonce?: number;
}

/** The page starts over for another person: nothing read for the last one is kept. */
export function RequestsDashboard(props: RequestsDashboardProps) {
  const who = useAuthStore((s) => s.user?.id ?? null);
  return (
    <Tooltip.Provider>
      <RequestsDashboardBody key={who ?? 'anonymous'} {...props} />
    </Tooltip.Provider>
  );
}

function RequestsDashboardBody({ scope = 'platform', api: injected, tracesApi: injectedTraces, nonce: outerNonce = 0 }: RequestsDashboardProps) {
  const t = useTranslations('requests');
  const tActivity = useTranslations('activity');
  const tc = useTranslations('common');
  const tabs = useMemo<TabItem<RequestsView>[]>(
    () => REQUESTS_TABS.map((tab) => ({ id: tab.id, label: t(`tabs.${tab.id}.label`), icon: TAB_ICONS[tab.id] })),
    [t],
  );
  const router = useRouter();
  const pathname = usePathname();
  const params = useSearchParams();
  const location = useMemo(() => requestsLocation(new URLSearchParams(params.toString())), [params]);
  const api = useMemo(() => injected ?? createRequestsApi(scope), [injected, scope]);
  const tracesApi = useMemo(() => injectedTraces ?? createTracesApi(), [injectedTraces]);
  const timeZone = useOrgTimeZone();

  const [refreshed, setRefreshed] = useState(0);
  const nonce = outerNonce + refreshed;
  const [summary, setSummary] = useState<RequestsSummary | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [last, setLast] = useState<RequestRow[] | null>(null);
  const [rows, setRows] = useState<RequestRow[]>([]);
  const [opened, setOpened] = useState<RequestRow | null>(null);
  const { window: frameWindow, offset } = location;
  // Live / Paused: one switch for the page (its header's corner) over Overview and Requests;
  // the tab shown reports its stream's state. A frame that does not end now has no live.
  const [paused, setPaused] = useState(false);
  const [liveState, setLiveState] = useState<LiveState>({ state: 'connecting' });
  const live = api.live ?? streamRequests;
  const refresh = useCallback(() => setRefreshed((n) => n + 1), []);

  const go = useCallback(
    (patch: Partial<RequestsLocation>) => {
      const query = requestsQuery({ ...location, ...patch });
      router.replace(query ? `${pathname}?${query}` : pathname, { scroll: false });
    },
    [location, pathname, router],
  );

  // The frame's figures: the Overview's, the Actors', and the header's count.
  useEffect(() => {
    let live = true;
    const bounds = frameBounds(frameWindow, offset, Date.now());
    setSummary(null);
    setFailure(null);
    setLast(null);
    void api.summary(bounds).then((read) => {
      if (!live) return;
      if (read.ok) setSummary(read.data);
      else setFailure(read);
    });
    void api.requests({ ...bounds, limit: LAST_REQUESTS }).then((read) => {
      if (live) setLast(read.ok ? read.data.requests : []);
    });
    return () => {
      live = false;
    };
  }, [api, frameWindow, offset, nonce]);

  // The open request: the one clicked, or the URL's, looked for among its actor's requests.
  const requestId = location.request;
  useEffect(() => {
    if (!requestId) {
      setOpened(null);
      return;
    }
    if (opened?.id === requestId) return;
    const held = [...rows, ...(last ?? [])].find((row) => row.id === requestId);
    if (held) {
      setOpened(held);
      return;
    }
    let live = true;
    const bounds = frameBounds(frameWindow, offset, Date.now());
    void api.requests({ ...bounds, actor: requestActor(requestId), limit: FIND_SCAN }).then((read) => {
      if (live) setOpened(read.ok ? (read.data.requests.find((row) => row.id === requestId) ?? null) : null);
    });
    return () => {
      live = false;
    };
  }, [api, requestId, opened, rows, last, frameWindow, offset]);

  const openRequest = useCallback(
    (row: RequestRow) => {
      setOpened(row);
      go({ view: 'requests', request: row.id });
    },
    [go],
  );
  const closeRequest = useCallback(() => go({ request: null }), [go]);
  const openActor = useCallback((actor: string) => go({ view: 'requests', actor, q: '', request: null }), [go]);
  const onFilters = useCallback((patch: { actor?: string; q?: string }) => go({ ...patch, request: null }), [go]);
  const onFrame = useCallback((patch: Partial<Pick<RequestsLocation, 'window' | 'offset'>>) => go(patch), [go]);

  useEffect(() => {
    if (!requestId) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') closeRequest();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [requestId, closeRequest]);

  // The Overview live: the requests recorded from now on counted into its figures and on top
  // of its last requests, without reading again.
  // Each request is counted once: the ones the Overview read are known by id.
  const counted = useRef(new Set<string>());
  useEffect(() => {
    counted.current = new Set((last ?? []).map((row) => row.id));
    // Only when a read answers, not as live adds to the list.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [last === null]);
  const onOverviewLive = useCallback((incoming: RequestRow[]) => {
    const fresh = incoming.filter((row) => !counted.current.has(row.id));
    if (fresh.length === 0) return;
    for (const row of fresh) counted.current.add(row.id);
    setSummary((current) => (current ? addRequestsToSummary(current, fresh) : current));
    setLast((current) => (current ? mergeLiveRequests(current, fresh, LAST_REQUESTS) : current));
  }, []);
  const overviewLive = useLiveStream({
    stream: live,
    enabled: location.view === 'overview' && !paused && offset === 0 && summary !== null && last !== null,
    query: { after: newestAt(last ?? []) ?? summary?.until ?? null },
    queryKey: `overview|${frameWindow}|${nonce}`,
    onEvents: onOverviewLive,
  });
  useEffect(() => {
    if (location.view === 'overview') setLiveState(overviewLive);
  }, [location.view, overviewLive]);

  const denied = failure && (failure.status === 401 || failure.status === 403);

  return (
    <div className="activity-root" data-requests-view={location.view} data-scope={scope}>
      <section className="activity-main">
        <Tabs items={tabs} value={location.view} onChange={(view) => go({ view, request: null })} label={t('tabs.label')} />
        <PageHeader
          leading={
            <span className="activity-head-icon" aria-hidden="true">
              <ArrowLeftRight size={18} />
            </span>
          }
          title={t('title')}
          badge={summary ? t('badge', { count: summary.total }) : undefined}
          description={t(`tabs.${location.view}.description`)}
          actions={
            <div className="activity-head-actions" data-page-actions="">
              {/* Refresh reads the frame and the requests again (live adds to the Overview's
                  figures, Refresh recounts them) and tries live again when it was unavailable. */}
              <Button
                variant="secondary"
                size="icon"
                aria-label={tc('refresh')}
                title={t('refreshTitle')}
                onClick={refresh}
              >
                <RefreshCw size={14} aria-hidden="true" />
              </Button>
              {location.view === 'actors' || denied ? null : (
                <LiveToggle
                  live={liveState}
                  paused={paused}
                  onPaused={setPaused}
                  onRetry={refresh}
                  noun="requests"
                  off={offset !== 0 ? tActivity('header.liveOff') : undefined}
                />
              )}
            </div>
          }
        />
        {denied ? (
          <EmptyState
            framed
            icon={<Lock size={22} strokeWidth={1.5} />}
            title={t('denied.title')}
            description={t('denied.description')}
          />
        ) : location.view === 'overview' ? (
          <RequestsOverview
            summary={summary}
            failure={failure}
            last={last}
            window={frameWindow}
            offset={offset}
            timeZone={timeZone}
            onFrame={onFrame}
            onOpenRequest={openRequest}
            onOpenActor={openActor}
          />
        ) : location.view === 'requests' ? (
          <RequestsTable
            api={api}
            actor={location.actor}
            q={location.q}
            frameWindow={frameWindow}
            offset={offset}
            selected={requestId}
            timeZone={timeZone}
            nonce={nonce}
            onFilters={onFilters}
            onFrame={onFrame}
            onOpen={openRequest}
            onRows={setRows}
            live={live}
            paused={paused || offset !== 0}
            onLiveState={setLiveState}
          />
        ) : failure ? (
          <RequestsFailure failure={failure} window={frameWindow} onFrame={onFrame} />
        ) : summary === null ? (
          <Loading label={tActivity('overview.reading')} />
        ) : (
          <RequestsActorsDatabase scope={scope} actors={summary.top_actors} timeZone={timeZone} onOpen={openActor} />
        )}
      </section>
      {location.view === 'requests' && opened && opened.id === requestId ? (
        <RequestInspector
          key={opened.id}
          row={opened}
          timeZone={timeZone}
          tracesApi={tracesApi}
          onClose={closeRequest}
          onOpenActor={openActor}
          onOpenTrace={(traceId) => router.push(systemTracePath(traceId))}
        />
      ) : null}
    </div>
  );
}
