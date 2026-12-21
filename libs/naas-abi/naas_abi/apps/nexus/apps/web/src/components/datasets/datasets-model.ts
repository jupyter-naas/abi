/** The datasets dashboard's figures: filters, groups, totals and how they read. */
import type { DatasetInfo, DatasetNamespaceAbout, DatasetsFilters } from './datasets-types';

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

/**
 * "3 tables": a count and its noun, the English way.
 * @deprecated Datasets writes its counts with next-intl (`datasets-format.ts`); kept for
 * `apps/lib/apps-count.ts` until its area moves to the catalog.
 */
export function plural(count: number, one: string, many: string = `${one}s`): string {
  return `${new Intl.NumberFormat('en-US').format(count)} ${count === 1 ? one : many}`;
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
