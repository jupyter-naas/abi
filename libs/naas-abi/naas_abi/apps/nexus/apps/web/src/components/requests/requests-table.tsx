'use client';

/**
 * The Requests tab: every API call of the frame, newest first across actors, narrowed on the
 * server to an actor and by a search (method, path, status, actor, ids); older pages on
 * demand. A row opens the inspector.
 */
import { useCallback, useEffect, useState } from 'react';
import { ArrowLeftRight, RefreshCw, X } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { SearchBox } from '@/components/ui/search-box';
import { Loading } from '@/components/ui/spinner';
import { Toolbar, ToolbarGroup } from '@/components/ui/toolbar';
import { settingsTable } from '@/components/settings/settings-ui';
import { cn } from '@/lib/utils';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import type { Failure } from '@/app/settings/system/data/data-api';
import { MethodPill, StatusCode } from '@/app/settings/system/data/services/activity-log';
import { FrameControls } from '@/components/activity/activity-overview';
import { frameBounds, type FrameWindow } from '@/components/activity/activity-model';
import { REQUESTS_PAGE, type RequestsApi } from './requests-api';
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
}) {
  const [rows, setRows] = useState<RequestRow[] | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [search, setSearch] = useState(q);
  const [refreshed, setRefreshed] = useState(0);
  const [bounds, setBounds] = useState(() => frameBounds(frameWindow, offset, Date.now()));

  useEffect(() => setSearch(q), [q]);
  useEffect(() => setBounds(frameBounds(frameWindow, offset, Date.now())), [frameWindow, offset, nonce, refreshed]);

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

  return (
    <section className="activity-events" aria-label="Requests">
      <Toolbar
        label="Requests toolbar"
        end={
          <Button variant="ghost" size="icon" aria-label="Refresh" title="Refresh" onClick={() => setRefreshed((n) => n + 1)}>
            <RefreshCw size={15} aria-hidden="true" />
          </Button>
        }
      >
        <ToolbarGroup className="flex-1">
          <SearchBox
            value={search}
            onChange={setSearch}
            placeholder="Search method, path, status, actor…"
            label="Search requests"
            className="max-w-sm flex-1"
          />
          {actor ? (
            <Button variant="secondary" size="sm" aria-label={`Every actor (now ${actor})`} title={actor} onClick={() => onFilters({ actor: '' })}>
              {actor} <X size={13} aria-hidden="true" />
            </Button>
          ) : null}
          <FrameControls
            window={frameWindow}
            onWindow={(next_) => onFrame({ window: next_, offset: 0 })}
            offset={offset}
            onOffset={(next_) => onFrame({ offset: next_ })}
          />
        </ToolbarGroup>
      </Toolbar>
      {failure ? <Notice tone="error">The request log cannot be read: {failure.reason}</Notice> : null}
      {rows === null ? (
        <Loading label="Reading the request log…" />
      ) : rows.length === 0 ? (
        failure ? null : (
          <EmptyState
            icon={<ArrowLeftRight size={22} strokeWidth={1.5} />}
            title={actor || q ? 'No request matches' : 'No request in this frame'}
            description={actor || q ? 'Change the actor or the search.' : 'Pick another frame.'}
          />
        )
      ) : (
        <>
          <div className={cn(settingsTable.wrapper, 'activity-table max-h-none')}>
            <table className={settingsTable.table}>
              <thead>
                <tr className={settingsTable.headRow}>
                  <th className={settingsTable.th}>Time</th>
                  <th className={settingsTable.th}>Method</th>
                  <th className={settingsTable.th}>Path</th>
                  <th className={settingsTable.th}>Status</th>
                  <th className={cn(settingsTable.th, 'text-right')}>Duration</th>
                  <th className={settingsTable.th}>Actor</th>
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
                    <td className={cn(settingsTable.td, 'max-w-[28rem] truncate font-mono text-xs')} title={row.path ?? undefined}>
                      {row.path ?? '—'}
                    </td>
                    <td className={settingsTable.td}>
                      <StatusCode status={row.status ?? undefined} />
                    </td>
                    <td className={cn(settingsTable.td, 'text-right tabular-nums text-xs')}>{formatDuration(row.duration_ms)}</td>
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
                {loadingOlder ? 'Loading…' : 'Load older'}
              </Button>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}

