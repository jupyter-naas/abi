/** The datasets dashboard's figures: filters, groups, totals and how they read. */
import { formatUpdated } from './dataset-table-model';
import type { DatasetInfo, DatasetNamespaceAbout, DatasetsFilters } from './datasets-types';

/** The tables kept by the namespace picker (none picked: every namespace) and the search
 *  (a table's name, its namespace or one of its columns, every word). */
export function filterDatasets(datasets: DatasetInfo[], namespaces: readonly string[], query: string): DatasetInfo[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return datasets.filter((dataset) => {
    if (namespaces.length > 0 && !namespaces.includes(dataset.namespace)) return false;
    if (words.length === 0) return true;
    const text = [dataset.name, dataset.namespace, dataset.namespace_label ?? '', ...dataset.columns.map((column) => column.name)].join(' ').toLowerCase();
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

/** What the deployment says of each namespace (`namespaces` of the list), put on its tables. */
export function withNamespaceAbout(tables: DatasetInfo[], about: DatasetNamespaceAbout[]): DatasetInfo[] {
  if (about.length === 0) return tables;
  const said = new Map(about.map((entry) => [entry.namespace, entry]));
  return tables.map((table) => {
    const entry = said.get(table.namespace);
    return entry
      ? { ...table, namespace_label: entry.label ?? null, namespace_description: entry.description ?? null }
      : table;
  });
}

/** A namespace's label and description, from its tables (the first that carries each). */
export function namespaceAbout(tables: DatasetInfo[]): { label: string | null; description: string | null } {
  return {
    label: tables.find((t) => t.namespace_label)?.namespace_label ?? null,
    description: tables.find((t) => t.namespace_description)?.namespace_description ?? null,
  };
}

/** The identifier to show under a namespace's label; null when the title is already that identifier. */
export function namespaceIdUnderLabel(namespace: string, tables: DatasetInfo[]): string | null {
  const label = namespaceAbout(tables).label;
  return label && label !== namespace ? namespace : null;
}

/** A namespace's description: the deployment's, else its tables and rows. */
export function namespaceDescription(tables: DatasetInfo[]): string {
  return namespaceAbout(tables).description ?? namespaceSubtitle(tables);
}

/** "3 tables · 12,480 rows" (a namespace card's subtitle); rows unknown: "3 tables". */
export function namespaceSubtitle(tables: DatasetInfo[]): string {
  const rows = sumKnown(tables.map((t) => t.rows)).total;
  return rows === null ? plural(tables.length, 'table') : `${plural(tables.length, 'table')} · ${plural(rows, 'row')}`;
}

/**
 * "12,480 rows · 6 cols · updated 2 h ago" (a table card's subtitle); what is unknown is left
 * out ("6 cols"). An old change reads as its date, in `timeZone` (the organization's).
 */
export function tableSubtitle(table: DatasetInfo, now: number = Date.now(), timeZone?: string): string {
  const parts: string[] = [];
  const rows = known(table.rows);
  if (rows !== null) parts.push(plural(rows, 'row'));
  parts.push(plural(table.columns.length, 'col'));
  const updated = formatUpdated(table.updated_at, now, timeZone);
  if (updated !== '—') parts.push(`updated ${updated}`);
  return parts.join(' · ');
}

/** The Volume figure's caveat (the KPI strip and the table page). */
export const VOLUME_NOTE = "Rows held in the catalog before their first flush aren't counted";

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
