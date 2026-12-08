'use client';

/**
 * Settings › Activity › Requests (#1873): who called the API, read from the activity log's
 * HTTP requests (what the Activity log page browsed actor by actor). One page in the pattern of
 * Activity: the tabs Overview · Requests · Actors in `?view=`, the page header with the number of
 * requests of the frame, then the tab. The frame (`window`, `offset`), the actor and search and
 * the open request (`request`) are in the URL too, so any state of the page is a link.
 *
 * `scope` and `api` are props from the start (#1877): the platform's whole log today.
 */
import '@/components/activity/activity.css';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { usePathname, useRouter, useSearchParams } from 'next/navigation';
import * as Tooltip from '@radix-ui/react-tooltip';
import { ArrowLeftRight, BarChart3, List, Lock, RefreshCw, Users } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { Loading } from '@/components/ui/spinner';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import type { Failure } from '@/app/settings/system/data/data-api';
import { useOrgTimeZone } from '@/app/settings/system/orchestrations/time-zone';
import { systemTracePath } from '@/app/settings/system/system-tabs';
import { createTracesApi, type TracesApi } from '@/app/settings/system/traces/traces-api';
import { frameBounds } from '@/components/activity/activity-model';
import { useAuthStore } from '@/stores/auth';
import { createRequestsApi, type RequestsApi } from './requests-api';
import { RequestInspector } from './request-inspector';
import { RequestsActorsDatabase } from './requests-actors-database';
import {
  REQUESTS_TABS,
  requestActor,
  requestsBadge,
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

const TABS: TabItem<RequestsView>[] = REQUESTS_TABS.map((tab) => ({ id: tab.id, label: tab.label, icon: TAB_ICONS[tab.id] }));

export const REQUESTS_TITLE = 'Requests';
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

  const meta = REQUESTS_TABS.find((tab) => tab.id === location.view);
  const denied = failure && (failure.status === 401 || failure.status === 403);

  return (
    <div className="activity-root" data-requests-view={location.view} data-scope={scope}>
      <section className="activity-main">
        <Tabs items={TABS} value={location.view} onChange={(view) => go({ view, request: null })} label="Requests views" />
        <PageHeader
          leading={
            <span className="activity-head-icon" aria-hidden="true">
              <ArrowLeftRight size={18} />
            </span>
          }
          title={REQUESTS_TITLE}
          badge={summary ? requestsBadge(summary.total) : undefined}
          description={meta?.description}
          actions={
            <Button variant="secondary" size="sm" onClick={() => setRefreshed((n) => n + 1)}>
              <RefreshCw size={14} aria-hidden="true" /> Refresh
            </Button>
          }
        />
        {denied ? (
          <EmptyState
            framed
            icon={<Lock size={22} strokeWidth={1.5} />}
            title="The request log is not yours to read"
            description="Reading who called the platform's API takes a platform administrator."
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
          />
        ) : failure ? (
          <Notice tone="error">The request log cannot be read: {failure.reason}</Notice>
        ) : summary === null ? (
          <Loading label="Reading the frame…" />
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
