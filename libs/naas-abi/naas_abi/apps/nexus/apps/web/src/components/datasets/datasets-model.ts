/** The datasets dashboard's figures: filters, groups, totals and how they read. */
import type { DatasetInfo, DatasetsFilters } from './datasets-types';

/** The tables kept by the namespace picker (none picked: every namespace) and the search
 *  (a table's name, its namespace or one of its columns, every word). */
export function filterDatasets(datasets: DatasetInfo[], namespaces: readonly string[], query: string): DatasetInfo[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return datasets.filter((dataset) => {
    if (namespaces.length > 0 && !namespaces.includes(dataset.namespace)) return false;
    if (words.length === 0) return true;
    const text = [dataset.name, dataset.namespace, ...dataset.columns.map((column) => column.name)].join(' ').toLowerCase();
    return words.every((word) => text.includes(word));
  });
}

/** The tables under their namespace, namespaces A–Z (tables in the order given). */
export function groupByNamespace(datasets: DatasetInfo[]): [string, DatasetInfo[]][] {
  const grouped = new Map<string, DatasetInfo[]>();
  for (const dataset of datasets) {
    const list = grouped.get(dataset.namespace) ?? [];
    list.push(dataset);
    grouped.set(dataset.namespace, list);
  }
  return [...grouped.entries()].sort(([a], [b]) => a.localeCompare(b));
}

/** A known count, or null for null, undefined, NaN or a negative. */
function known(value: number | null | undefined): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null;
}

/** The sum of the known values: null when none is known; `partial` when some are not. */
export function sumKnown(values: (number | null | undefined)[]): { total: number | null; partial: boolean } {
  let total: number | null = null;
  let unknown = 0;
  for (const value of values) {
    const k = known(value);
    if (k === null) unknown += 1;
    else total = (total ?? 0) + k;
  }
  return { total, partial: total !== null && unknown > 0 };
}

export interface DatasetsTotals {
  namespaces: number;
  tables: number;
  /** Rows of the tables counted; null when none could be. */
  rows: number | null;
  /** Some tables have no count: `rows` is a lower bound. */
  rowsPartial: boolean;
  /** Bytes of the tables measured; null when none could be. */
  sizeBytes: number | null;
  sizePartial: boolean;
}

/**
 * The KPI strip's figures over `tables` (the filtered ones). A table with no row count (or
 * size) is unknown, not zero: the total sums the known ones and says it is partial; with
 * none known it is null ("—").
 */
export function datasetsTotals(tables: DatasetInfo[]): DatasetsTotals {
  const rows = sumKnown(tables.map((t) => t.rows));
  const size = sumKnown(tables.map((t) => t.size_bytes));
  return {
    namespaces: new Set(tables.map((t) => t.namespace)).size,
    tables: tables.length,
    rows: rows.total,
    rowsPartial: rows.partial,
    sizeBytes: size.total,
    sizePartial: size.partial,
  };
}

const COUNT = new Intl.NumberFormat('en-US');

/** "12,480", or "—" when unknown. */
export function formatRows(value: number | null | undefined): string {
  const k = known(value);
  return k === null ? '—' : COUNT.format(k);
}

const MO = new Intl.NumberFormat('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 });

/** Bytes in decimal megabytes, one decimal: "184.2 Mo"; "—" when unknown. */
export function formatMo(bytes: number | null | undefined): string {
  const k = known(bytes);
  return k === null ? '—' : `${MO.format(k / 1_000_000)} Mo`;
}

export function plural(count: number, one: string, many: string = `${one}s`): string {
  return `${COUNT.format(count)} ${count === 1 ? one : many}`;
}

/** "3 tables · 12,480 rows" (a namespace card's subtitle); rows unknown: "3 tables". */
export function namespaceSubtitle(tables: DatasetInfo[]): string {
  const rows = sumKnown(tables.map((t) => t.rows)).total;
  return rows === null ? plural(tables.length, 'table') : `${plural(tables.length, 'table')} · ${plural(rows, 'row')}`;
}

/** "12,480 rows · 6 cols" (a table card's subtitle); rows unknown: "6 cols". */
export function tableSubtitle(table: DatasetInfo): string {
  const cols = plural(table.columns.length, 'col');
  const rows = known(table.rows);
  return rows === null ? cols : `${plural(rows, 'row')} · ${cols}`;
}

/** The active filters in words, e.g. ["2 namespaces", "'invoice'"]; empty when none is. */
export function filterParts(filters: DatasetsFilters): string[] {
  const parts: string[] = [];
  if (filters.namespaces.length === 1) parts.push(filters.namespaces[0]);
  else if (filters.namespaces.length > 1) parts.push(plural(filters.namespaces.length, 'namespace'));
  const query = filters.query.trim();
  if (query) parts.push(`'${query}'`);
  return parts;
}

/** A namespace card's chips: the first `max` table names and "+N more". */
export function tableChips(names: string[], max = 6): { names: string[]; more: string | null } {
  if (names.length <= max) return { names, more: null };
  return { names: names.slice(0, max), more: `+${names.length - max} more` };
}
