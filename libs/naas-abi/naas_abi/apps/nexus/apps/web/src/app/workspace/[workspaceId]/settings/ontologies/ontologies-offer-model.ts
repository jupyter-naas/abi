/**
 * Features › Ontologies above a workspace (#1913), laid out as Settings › Users: one row per
 * ontology file of the deployment and whether the offer edited ("<O> access", or what a new
 * organization starts with) lets its workspaces offer it: every file (the
 * ones added later too) or those named. A file a policy above closes stays closed: never offered
 * here, still taken back. Pure: the view is `ontologies-offer.tsx`.
 */
import { msg, type Text } from '@/i18n/message';
import type { OntologyRow } from '@/lib/access-model/workspace-offer';

/** What a row says under its switch: why it cannot change, or that the catalog lost it. */
export function ontologyNote(row: OntologyRow): Text | null {
  if (row.platform) return msg('settings.workspace.ontologies.notes.platform');
  if (row.reason) return row.reason;
  if (!row.available) return msg('settings.workspace.ontologies.notes.unavailable');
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
/** The table's columns, headed in the page's words (`columns.<id>`). */
export const ONTOLOGY_COLUMN_SPECS: readonly { id: OntologyColumnId; className?: string }[] = [
  { id: 'name' },
  { id: 'module' },
  { id: 'offered', className: 'w-28' },
];

/** Shows a `Text` in the page's language (`useText()`). */
export type Translate = (text: Text) => string;

const offeredLabel = (row: OntologyRow) => row.offered ? msg('settings.workspace.ontologies.offered') : msg('settings.workspace.ontologies.notOffered');

export function ontologyCellValues(row: OntologyRow, column: OntologyColumnId, tr: Translate): string[] {
  if (column === 'name') return [row.label];
  if (column === 'module') return [row.module ?? ''];
  return [tr(offeredLabel(row))];
}

export function ontologySearchTexts(row: OntologyRow, tr: Translate): string[] {
  return [row.label, row.id, row.module ?? '', tr(offeredLabel(row)), row.closed_above ? tr(msg('settings.workspace.ontologies.search.closedAbove')) : ''];
}

/** The export's columns, headed in the page's words (`columns.<id>`). */
export const ONTOLOGY_EXPORT_COLUMNS = ['name', 'id', 'module', 'offered', 'closedAbove'] as const;

export function ontologyExportRow(row: OntologyRow, tr: Translate): string[] {
  const yesNo = (value: boolean) => tr(value ? msg('common.yes') : msg('common.no'));
  return [row.label, row.id, row.module ?? '', yesNo(row.offered), yesNo(!!row.closed_above)];
}
