'use client';

/**
 * The Events tab: the event log as a table, newest first, narrowed on the server by type and
 * by a search over the whole payload; older pages on demand. A row opens the inspector.
 */
import { useCallback, useEffect, useState } from 'react';
import { RefreshCw, ScrollText } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Select } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { SearchBox } from '@/components/ui/search-box';
import { Loading } from '@/components/ui/spinner';
import { Toolbar, ToolbarGroup } from '@/components/ui/toolbar';
import { settingsTable } from '@/components/settings/settings-ui';
import { cn } from '@/lib/utils';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import type { Failure } from '@/app/settings/system/data/data-api';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { EVENTS_PAGE, type ActivityApi } from './activity-api';
import { eventActor, eventTime, isErrorType, typeLabel, typeService } from './activity-model';
import type { EventTypeRow } from './activity-types';

/** The lowest seq of the rows held: the next page is older than it. */
export function oldestSeq(rows: PlatformEvent[]): number | null {
  let min: number | null = null;
  for (const row of rows) {
    if (typeof row._seq === 'number' && (min === null || row._seq < min)) min = row._seq;
  }
  return min;
}

export function ActivityEvents({
  api,
  types,
  type,
  q,
  selected,
  timeZone,
  nonce,
  onFilters,
  onOpen,
  onRows,
}: {
  api: ActivityApi;
  types: EventTypeRow[];
  type: string;
  q: string;
  /** The open event's IRI. */
  selected: string | null;
  timeZone?: string;
  nonce: number;
  onFilters: (patch: { type?: string; q?: string }) => void;
  onOpen: (event: PlatformEvent) => void;
  /** The rows held, for the inspector (its graph draws them). */
  onRows: (rows: PlatformEvent[]) => void;
}) {
  const [rows, setRows] = useState<PlatformEvent[] | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [more, setMore] = useState(true);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [search, setSearch] = useState(q);
  const [refreshed, setRefreshed] = useState(0);

  useEffect(() => setSearch(q), [q]);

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
    void api.events({ type, q, limit: EVENTS_PAGE }).then((read) => {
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
  }, [api, type, q, nonce, refreshed]);

  useEffect(() => {
    if (rows) onRows(rows);
  }, [rows, onRows]);

  const loadOlder = useCallback(async () => {
    if (!rows) return;
    setLoadingOlder(true);
    const read = await api.events({ type, q, limit: EVENTS_PAGE, beforeSeq: oldestSeq(rows) });
    setLoadingOlder(false);
    if (!read.ok) {
      setFailure(read);
      return;
    }
    const held = new Set(rows.map((row) => row._uri));
    setRows([...rows, ...read.data.filter((row) => !held.has(row._uri))]);
    setMore(read.data.length >= EVENTS_PAGE);
  }, [api, rows, type, q]);

  return (
    <section className="activity-events" aria-label="Events">
      <Toolbar
        label="Events toolbar"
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
            placeholder="Search the whole log…"
            label="Search events"
            className="max-w-sm flex-1"
          />
          <Select
            aria-label="Event type"
            className="activity-type-select"
            value={type}
            onChange={(event) => onFilters({ type: event.target.value })}
          >
            <option value="">All event types</option>
            {types.map((t) => (
              <option key={t.uri} value={t.uri}>
                {t.label}
              </option>
            ))}
          </Select>
        </ToolbarGroup>
      </Toolbar>
      {failure ? <Notice tone="error">The event log cannot be read: {failure.reason}</Notice> : null}
      {rows === null ? (
        <Loading label="Reading the event log…" />
      ) : rows.length === 0 ? (
        failure ? null : (
          <EmptyState
            icon={<ScrollText size={22} strokeWidth={1.5} />}
            title={type || q ? 'No event matches' : 'No event recorded yet'}
            description={type || q ? 'Change the type or the search.' : 'Events appear here as the platform records them.'}
          />
        )
      ) : (
        <>
          <div className={cn(settingsTable.wrapper, 'activity-table max-h-none')}>
            <table className={settingsTable.table}>
              <thead>
                <tr className={settingsTable.headRow}>
                  <th className={settingsTable.th}>Time</th>
                  <th className={settingsTable.th}>Type</th>
                  <th className={settingsTable.th}>Service</th>
                  <th className={settingsTable.th}>Actor</th>
                  <th className={cn(settingsTable.th, 'text-right')}>Seq</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((event) => (
                  <tr
                    key={event._uri}
                    className={cn(settingsTable.row, 'activity-row')}
                    aria-selected={event._uri === selected}
                    data-event={event._uri}
                    tabIndex={0}
                    onClick={() => onOpen(event)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        onOpen(event);
                      }
                    }}
                  >
                    <td className={cn(settingsTable.td, 'whitespace-nowrap text-xs')}>{absoluteTime(eventTime(event), timeZone)}</td>
                    <td className={cn(settingsTable.td, isErrorType(event._class_uri) && 'text-destructive')}>
                      {typeLabel(event._class_uri)}
                    </td>
                    <td className={cn(settingsTable.td, 'text-xs text-muted-foreground')}>{typeService(event._class_uri)}</td>
                    <td className={cn(settingsTable.td, 'font-mono text-xs')}>{eventActor(event) ?? '—'}</td>
                    <td className={cn(settingsTable.td, 'text-right tabular-nums text-xs')}>{event._seq ?? ''}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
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
