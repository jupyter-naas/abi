/**
 * Features › Ontologies above a workspace (#1913), laid out as Settings › Users: one row per
 * ontology file of the deployment and whether the offer edited ("<O> offer", the platform's limit
 * on it, or what a new organization starts with) lets its workspaces offer it: every file (the
 * ones added later too) or those named. A file a policy above closes stays closed: never offered
 * here, still taken back. Pure: the view is `ontologies-offer.tsx`.
 */
import type { SettingsColumn } from '@/components/settings/users-table/settings-table';
import type { OntologyRow } from '@/lib/access-model/workspace-offer';

/** What a row says under its switch: why it cannot change, or that the catalog lost it. */
export function ontologyNote(row: OntologyRow): string | null {
  if (row.reason) return row.reason;
  if (!row.available) return 'Unavailable in the current catalog: offered here only.';
  return null;
}

/** Whether a row's switch may turn on: a file closed above is never offered here. */
export function ontologyOpens(row: OntologyRow): boolean {
  return row.editable && !row.closed_above;
}

/** What a batch change sends: each row of `keys` that may change and is not yet `on`. */
export function ontologyBulkChanges(rows: OntologyRow[], keys: Iterable<string>, on: boolean): Record<string, boolean> {
  const picked = new Set(keys);
  return Object.fromEntries(
    rows
      .filter((row) => picked.has(row.id) && row.editable && row.offered !== on && (!on || ontologyOpens(row)))
      .map((row) => [row.id, on])
  );
}

export type OntologyColumnId = 'name' | 'module' | 'offered';
export const ONTOLOGY_COLUMNS: SettingsColumn<OntologyColumnId>[] = [
  { id: 'name', label: 'Ontology' },
  { id: 'module', label: 'Module' },
  { id: 'offered', label: 'Offered', className: 'w-28' },
];

const offeredLabel = (row: OntologyRow) => (row.offered ? 'Offered' : 'Not offered');

export function ontologyCellValues(row: OntologyRow, column: OntologyColumnId): string[] {
  if (column === 'name') return [row.label];
  if (column === 'module') return [row.module ?? ''];
  return [offeredLabel(row)];
}

export function ontologySearchTexts(row: OntologyRow): string[] {
  return [row.label, row.id, row.module ?? '', offeredLabel(row), row.closed_above ? 'closed above' : ''];
}

export const ONTOLOGY_EXPORT_HEADERS = ['Ontology', 'Id', 'Module', 'Offered', 'Closed above'];

export function ontologyExportRow(row: OntologyRow): string[] {
  return [row.label, row.id, row.module ?? '', row.offered ? 'Yes' : 'No', row.closed_above ? 'Yes' : 'No'];
}
