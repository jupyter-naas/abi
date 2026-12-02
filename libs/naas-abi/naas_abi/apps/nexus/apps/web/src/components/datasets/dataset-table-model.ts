/** The table page's figures and URL: its tab, its stats, its SQL and its grids. */
import type { DatasetColumn, DatasetInfo, DatasetQueryResult, DatasetSnapshot } from './datasets-types';

/** The tabs the page always has. History (#1687) and Lineage (#1688) come as `extraTabs`. */
/** Schema first (what the table holds), then SQL and Data. */
export const CORE_TABS = ['schema', 'sql', 'data'] as const;
export type CoreTab = (typeof CORE_TABS)[number];
export const DEFAULT_TAB: CoreTab = 'schema';

/** The tab `?tab=` names when it is one of `ids`, else the first of them (Schema). */
export function tabFromParams(params: URLSearchParams | null | undefined, ids: readonly string[]): string {
  const asked = params?.get('tab');
  if (asked && ids.includes(asked)) return asked;
  return ids[0] ?? DEFAULT_TAB;
}

/** The query string with `tab` set (the default tab drops it); every other parameter kept. */
export function withTab(params: URLSearchParams | null | undefined, tab: string, defaultTab: string = DEFAULT_TAB): string {
  const next = new URLSearchParams(params?.toString() ?? '');
  if (tab === defaultTab) next.delete('tab');
  else next.set('tab', tab);
  return next.toString();
}

/** `SELECT * FROM "<table>" LIMIT 100`, the name quoted. */
export function defaultSql(name: string): string {
  return `SELECT * FROM "${name.replace(/"/g, '""')}" LIMIT 100`;
}

/** A known count, or null for null, undefined, NaN or a negative. */
function known(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

export interface TableStats {
  /** Rows in the table; null when nobody counted them. */
  rows: number | null;
  columns: number;
  primaryKey: string[];
  /** When the table last changed (ISO), null when unknown (#1687). */
  updatedAt: string | null;
  /** Bytes in its data files, null when unknown (#1687). */
  sizeBytes: number | null;
}

/**
 * The stat strip's figures. `described` is the table's own description (its columns, and
 * on Platform its row count), `listed` its entry in the list (rows, size, updated: the
 * workspace's `describe` has none of them). The first known value wins.
 */
export function tableStats(described: DatasetInfo | null, listed: DatasetInfo | null | undefined): TableStats {
  const info = described ?? listed ?? null;
  return {
    rows: known(described?.rows) ?? known(listed?.rows),
    columns: info?.columns.length ?? 0,
    primaryKey: info?.primary_key ?? [],
    updatedAt: described?.updated_at || listed?.updated_at || null,
    sizeBytes: known(described?.size_bytes) ?? known(listed?.size_bytes),
  };
}

function safeFormat(options: Intl.DateTimeFormatOptions, timeZone: string | undefined): Intl.DateTimeFormat {
  try {
    return new Intl.DateTimeFormat('en-GB', { ...options, timeZone });
  } catch {
    return new Intl.DateTimeFormat('en-GB', options);
  }
}

/**
 * "just now", "5 min ago", "3 h ago", "2 d ago", then the date (in `timeZone`, the
 * organization's: the browser's when undefined); "—" when unknown.
 */
export function formatUpdated(iso: string | null | undefined, now: number = Date.now(), timeZone?: string): string {
  if (!iso) return '—';
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return '—';
  const minutes = Math.floor((now - at) / 60_000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days} d ago`;
  return safeFormat({ day: 'numeric', month: 'short', year: 'numeric' }, timeZone).format(at);
}

/** "1 Dec 2026, 14:05" in `timeZone` (the organization's; the browser's when undefined); "" when unknown. */
export function formatAbsolute(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return '';
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return '';
  return safeFormat({ day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }, timeZone).format(at);
}

/** When the table last changed by its history (oldest first): the last snapshot's date, or null. */
export function historyUpdatedAt(snapshots: readonly DatasetSnapshot[] | null | undefined): string | null {
  return snapshots && snapshots.length > 0 ? snapshots[snapshots.length - 1].created_at || null : null;
}

export interface HistoryRow extends DatasetSnapshot {
  /** The newest snapshot: the table as it is now. */
  latest: boolean;
}

/** The History tab's rows: newest first, the newest marked latest. */
export function historyRows(snapshots: readonly DatasetSnapshot[]): HistoryRow[] {
  return [...snapshots].reverse().map((snapshot, i) => ({ ...snapshot, latest: i === 0 }));
}

/** A query result as the grid's columns (typed when the schema knows them) and row arrays. */
export function resultGrid(
  result: DatasetQueryResult,
  schema: readonly DatasetColumn[] = [],
): { columns: { name: string; type?: string }[]; rows: unknown[][] } {
  const types = new Map(schema.map((column) => [column.name, column.type]));
  return {
    columns: result.columns.map((name) => ({ name, type: types.get(name) || undefined })),
    rows: result.rows.map((row) => result.columns.map((name) => row[name])),
  };
}
