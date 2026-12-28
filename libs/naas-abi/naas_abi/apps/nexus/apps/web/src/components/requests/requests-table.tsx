'use client';

/**
 * The Requests tab: every API call of the frame, newest first across actors, narrowed on the
 * server to an actor and by a search (method, path, status, actor, ids); older pages on
 * demand. A row opens the inspector. As Activity's Events (#1916): no frame of its own (its
 * bar, then the table, the page scrolling them), Refresh and Live in the page's header. Live,
 * the requests recorded from then on that the actor and search keep arrive on top
 * (`requests-live`); Paused, they wait.
 */
import { useCallback, useEffect, useState } from 'react';
import { ArrowLeftRight, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { useFormatter, useTranslations } from 'next-intl';
import { SearchBox } from '@/components/ui/search-box';
import { Loading } from '@/components/ui/spinner';
import { settingsTable } from '@/components/settings/settings-ui';
import { cn } from '@/lib/utils';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import type { Failure } from '@/app/settings/system/data/data-api';
import { MethodPill, StatusCode } from '@/app/settings/system/data/services/activity-log';
import { FrameControls } from '@/components/activity/activity-overview';
import { frameBounds, type FrameWindow } from '@/components/activity/activity-model';
import { useLiveStream, type LiveState } from '@/components/activity/activity-live-ui';
import { REQUESTS_PAGE, type RequestsApi } from './requests-api';
import { mergeLiveRequests, newestAt, type LiveRequestsStream } from './requests-live';
import { RequestsFailure } from './requests-failure';
import { actorLabel, formatDuration } from './requests-model';
import type { RequestRow } from './requests-types';

export function RequestsTable({
  api,
  actor,
  q,
  frameWindow,
  offset,
  selected,
  timeZone,
  nonce,
  onFilters,
  onFrame,
  onOpen,
  onRows,
  live,
  paused,
  onLiveState,
}: {
  api: RequestsApi;
  actor: string;
  q: string;
  frameWindow: FrameWindow;
  offset: number;
  /** The open request's id. */
  selected: string | null;
  timeZone?: string;
  nonce: number;
  onFilters: (patch: { actor?: string; q?: string }) => void;
  onFrame: (patch: { window?: FrameWindow; offset?: number }) => void;
  onOpen: (row: RequestRow) => void;
  /** The rows held, for the inspector. */
  onRows: (rows: RequestRow[]) => void;
  live: LiveRequestsStream;
  /** Paused, or a frame that does not end now: nothing arrives live. */
  paused: boolean;
  /** What the stream does, for the page's Live. */
  onLiveState: (state: LiveState) => void;
}) {
  const t = useTranslations('requests.table');
  const tc = useTranslations('common');
  const format = useFormatter();
  const [rows, setRows] = useState<RequestRow[] | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [search, setSearch] = useState(q);
  const [bounds, setBounds] = useState(() => frameBounds(frameWindow, offset, Date.now()));

  useEffect(() => setSearch(q), [q]);
  useEffect(() => setBounds(frameBounds(frameWindow, offset, Date.now())), [frameWindow, offset, nonce]);

  // The search reaches the URL (and the server) once typing pauses.
  useEffect(() => {
    if (search === q) return;
    const timer = window.setTimeout(() => onFilters({ q: search.trim() }), 350);
    return () => window.clearTimeout(timer);
  }, [search, q, onFilters]);

  useEffect(() => {
    let live = true;
    setRows(null);
    setFailure(null);
    void api.requests({ ...bounds, actor, q, limit: REQUESTS_PAGE }).then((read) => {
      if (!live) return;
      if (read.ok) {
        setRows(read.data.requests);
        setNext(read.data.next);
      } else {
        setFailure(read);
        setRows([]);
        setNext(null);
      }
    });
    return () => {
      live = false;
    };
  }, [api, bounds, actor, q]);

  useEffect(() => {
    if (rows) onRows(rows);
  }, [rows, onRows]);

  const loadOlder = useCallback(async () => {
    if (!rows || !next) return;
    setLoadingOlder(true);
    const read = await api.requests({ ...bounds, actor, q, limit: REQUESTS_PAGE, before: next });
    setLoadingOlder(false);
    if (!read.ok) {
      setFailure(read);
      return;
    }
    const held = new Set(rows.map((row) => row.id));
    setRows([...rows, ...read.data.requests.filter((row) => !held.has(row.id))]);
    setNext(read.data.next);
  }, [api, rows, next, bounds, actor, q]);

  const onLive = useCallback(
    (incoming: RequestRow[]) => setRows((current) => (current ? mergeLiveRequests(current, incoming) : current)),
    [],
  );
  const liveState = useLiveStream({
    stream: live,
    enabled: !paused && rows !== null && failure === null,
    query: { actor, q, after: newestAt(rows ?? []) ?? bounds.until },
    queryKey: `${actor}|${q}|${bounds.since}|${bounds.until}`,
    onEvents: onLive,
  });
  // The page's one Live (its header) shows this stream's state.
  useEffect(() => onLiveState(liveState), [liveState, onLiveState]);

  return (
    <section className="activity-requests-db" aria-label={t('label')} data-requests="">
      <div className="activity-requests-bar" role="toolbar" aria-label={t('toolbar')}>
        <SearchBox
          value={search}
          onChange={setSearch}
          placeholder={t('searchPlaceholder')}
          label={t('searchLabel')}
          className="max-w-sm flex-1"
        />
        {actor ? (
          <Button variant="secondary" size="sm" aria-label={t('everyActor', { actor })} title={actor} onClick={() => onFilters({ actor: '' })}>
            {actor} <X size={13} aria-hidden="true" />
          </Button>
        ) : null}
        <FrameControls
          window={frameWindow}
          onWindow={(next_) => onFrame({ window: next_, offset: 0 })}
          offset={offset}
          onOffset={(next_) => onFrame({ offset: next_ })}
        />
      </div>
      {failure ? <RequestsFailure failure={failure} window={frameWindow} onFrame={onFrame} /> : null}
      {rows === null ? (
        <Loading label={t('reading')} />
      ) : rows.length === 0 ? (
        failure ? null : (
          <EmptyState
            icon={<ArrowLeftRight size={22} strokeWidth={1.5} />}
            title={actor || q ? t('noMatch') : t('emptyTitle')}
            description={actor || q ? t('noMatchDescription') : t('emptyDescription')}
          />
        )
      ) : (
        <>
          <div className={cn(settingsTable.wrapper, 'activity-table max-h-none')}>
            <table className={settingsTable.table}>
              <thead>
                <tr className={settingsTable.headRow}>
                  <th className={settingsTable.th}>{tc('time')}</th>
                  <th className={settingsTable.th}>{t('columns.method')}</th>
                  <th className={settingsTable.th}>{t('columns.path')}</th>
                  <th className={settingsTable.th}>{tc('status')}</th>
                  <th className={cn(settingsTable.th, 'text-end')}>{tc('duration')}</th>
                  <th className={settingsTable.th}>{tc('actor')}</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr
                    key={row.id}
                    className={cn(settingsTable.row, 'activity-row')}
                    aria-selected={row.id === selected}
                    data-request={row.id}
                    tabIndex={0}
                    onClick={() => onOpen(row)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onOpen(row);
                      }
                    }}
                  >
                    <td className={cn(settingsTable.td, 'whitespace-nowrap text-xs')}>{absoluteTime(row.at, timeZone)}</td>
                    <td className={settingsTable.td}>
                      <MethodPill method={row.method ?? undefined} />
                    </td>
                    <td className={cn(settingsTable.td, 'activity-path own-direction max-w-[28rem] truncate font-mono text-xs')} title={row.path ?? undefined}>
                      {row.path ?? '—'}
                    </td>
                    <td className={settingsTable.td}>
                      <StatusCode status={row.status ?? undefined} />
                    </td>
                    <td className={cn(settingsTable.td, 'text-end tabular-nums text-xs')}>{formatDuration(format, row.duration_ms)}</td>
                    <td className={cn(settingsTable.td, 'text-xs')} title={row.actor}>
                      {actorLabel(row)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {next ? (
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

