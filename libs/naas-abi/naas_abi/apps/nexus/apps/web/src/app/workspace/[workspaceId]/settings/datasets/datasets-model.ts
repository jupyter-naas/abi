/**
 * Settings › Datasets (`GET` / `PUT /api/workspaces/{id}/offer/datasets`, or an organization's):
 * the deployment's dataset namespaces and whether the workspace uses each (#1935). A workspace uses
 * its own namespaces (placed in it), those the deployment shares and those "<W> access" gives
 * (`GivenDatasets`), less what it or "<O> access" above it closes (`OfferDatasetsDeny`). On a
 * workspace's own page (`gives`), checking a namespace gives it: only who holds it does (the
 * platform admin; `givable`); unchecking takes a given one back, or closes a shared one. Elsewhere
 * (an organization, another policy) checking reopens and unchecking closes. Reopening lifts a Deny
 * of the bound, which only the platform admin does (IAM says so on save). Pure: the view is
 * `datasets.tsx`.
 */

import { msg, type Message, type Text } from '@/i18n/message';

export type PolicyRef = { id: string; name: string; owner_scope: string };

/** Why a workspace may use a namespace: its own, shared by the deployment, given by its offer; a
 *  person's own or another workspace's own; null: nothing opens it. */
export type DatasetSource = 'own' | 'shared' | 'given' | 'person' | 'workspace' | null;

/** One dataset of a namespace: offered with its namespace, or closed alone (`<namespace>/<name>`). */
export type DatasetEntry = {
  name: string;
  /** Given by the workspace's offer (alone, or with its namespace). */
  given?: boolean;
  /** The caller may give it (they hold it). */
  givable?: boolean;
  offered: boolean;
  closed_above: boolean;
  /** Changeable here: its namespace offered, and not closed above. */
  editable: boolean;
  reason: string | null;
};

export type DatasetRow = {
  namespace: string;
  /** How many datasets the deployment holds in it (0: closed, then gone from the deployment). */
  tables: number;
  /** Its datasets, A to Z, each offered or not: unfolded under the namespace, as a module's items. */
  datasets?: DatasetEntry[];
  available: boolean;
  /** What the deployment says of it (`dataset_namespaces`). */
  label?: string | null;
  description?: string | null;
  /** Why the workspace may use it (a workspace's own page only). */
  source?: DatasetSource;
  /** Given whole by the workspace's offer. */
  given?: boolean;
  /** The caller may give it (they hold it: the platform admin). */
  givable?: boolean;
  /** Used here: closed neither by this policy nor by the one above. */
  offered: boolean;
  /** Closed by the organization ("<O> access"): no workspace reopens it. */
  closed_above: boolean;
  editable: boolean;
  reason: string | null;
};

export type DatasetsState = {
  workspace_id: string;
  scope: string;
  access_policy: PolicyRef | null;
  /** The policy read: "<W> access" by default, or another policy of the workspace. */
  policy?: PolicyRef | null;
  ceiling: PolicyRef | null;
  editable: boolean;
  /** A workspace's own page: checking gives, unchecking takes back (or closes a shared one). */
  gives?: boolean;
  rows: DatasetRow[];
  error: string | null;
};

/** Whether a namespace opens by checking it: a shared one reopens; any other is given, which
 *  only who holds it does. Elsewhere than a workspace's own page, every editable row reopens. */
function opens(source: DatasetSource | undefined, givable: boolean | undefined): boolean {
  return source === undefined || source === 'shared' || givable === true;
}

/** Whether the row's switch may change now: unchecking an editable row, checking one the caller
 *  may open (a shared one, or one they may give). */
export function rowSwitchable(row: DatasetRow): boolean {
  return row.editable && (row.offered || opens(row.source, row.givable));
}

/** The same for one dataset of a namespace. */
export function datasetSwitchable(row: DatasetRow, dataset: DatasetEntry): boolean {
  return dataset.editable && (dataset.offered || opens(row.source, dataset.givable) || row.given === true);
}

/** What the Source column says (a message of the catalog; nothing for a row with no source). */
export function sourceLabel(row: DatasetRow): Text {
  if (row.source) return msg(`settings.workspace.datasets.sources.${row.source}`);
  return row.source === null ? msg('settings.workspace.datasets.sources.notGiven') : '';
}

/** What a save sends: each namespace whose draft is not what it holds (`{namespace: offered}`). */
export function changesFrom(rows: DatasetRow[], drafts: Record<string, boolean>): Record<string, boolean> {
  return Object.fromEntries(
    rows.flatMap((row) => {
      const draft = drafts[row.namespace];
      return draft === undefined || draft === row.offered ? [] : [[row.namespace, draft]];
    })
  );
}

/** What a batch change sends: each editable row of `keys` not yet `on` (`{namespace: on}`). */
export function bulkChanges(rows: DatasetRow[], keys: Iterable<string>, on: boolean): Record<string, boolean> {
  const picked = new Set(keys);
  return Object.fromEntries(
    rows
      .filter((row) => picked.has(row.namespace) && rowSwitchable(row) && row.offered !== on)
      .map((row) => [row.namespace, on])
  );
}

/** What a batch change sends for the datasets checked (`{"hr/pay": on}`): each editable one of
 *  `keys` not yet `on`. */
export function bulkDatasetChanges(rows: DatasetRow[], keys: Iterable<string>, on: boolean): Record<string, boolean> {
  const picked = new Set(keys);
  return Object.fromEntries(
    rows.flatMap((row) =>
      (row.datasets ?? [])
        .filter(
          (dataset) =>
            picked.has(datasetKey(row.namespace, dataset.name)) && datasetSwitchable(row, dataset) && dataset.offered !== on
        )
        .map((dataset) => [datasetKey(row.namespace, dataset.name), on] as const)
    )
  );
}

/** What a row says under its switch: why it cannot change, or that the deployment lost it. */
export function rowNote(row: DatasetRow): Text | null {
  if (row.reason) return row.reason;
  if (!row.available) return row.given ? msg('settings.workspace.datasets.notes.goneGiven') : msg('settings.workspace.datasets.notes.goneClosed');
  if (row.editable && !row.offered && !opens(row.source, row.givable)) return msg('settings.workspace.datasets.notes.holderGives');
  return null;
}

/** The key a change of one dataset is sent under (`{"hr/pay": false}`), as the offer names it. */
export function datasetKey(namespace: string, name: string): string {
  return `${namespace}/${name}`;
}

/** What the namespace's row says beside its switch: whole, how many of its datasets, or none. */
export function namespaceSummary(row: DatasetRow): Message {
  if (row.source === 'own') return msg('settings.workspace.datasets.sources.own');
  if (!row.offered) return msg('settings.workspace.datasets.notOffered');
  const datasets = row.datasets ?? [];
  const offered = datasets.filter((dataset) => dataset.offered).length;
  if (datasets.length === 0 || offered === datasets.length) return msg('settings.workspace.datasets.wholeNamespace');
  return msg('settings.workspace.datasets.someOf', { offered, count: datasets.length });
}

/** The columns of the table: each sorts and filters, as Settings › Users. */
export type DatasetColumnId = 'namespace' | 'tables' | 'source' | 'offered';
/** The table's columns, headed in the page's words (`columns.<id>`). */
export const DATASET_COLUMN_IDS: readonly DatasetColumnId[] = ['namespace', 'tables', 'source', 'offered'];

/** Shows a `Text` in the page's language (`useText()`). */
export type Translate = (text: Text) => string;

/** What a column filter sees of a row (what it holds, not an unsaved draft). */
export function datasetCellValues(row: DatasetRow, column: DatasetColumnId, tr: Translate): string[] {
  if (column === 'namespace') return [row.namespace];
  if (column === 'tables') return [String(row.tables)];
  if (column === 'source') return [tr(sourceLabel(row))];
  return [tr(row.offered ? msg('settings.workspace.datasets.offered') : msg('settings.workspace.datasets.notOffered'))];
}

/** What a column sorts on: the number of datasets as a number. */
export function datasetSortValue(row: DatasetRow, column: DatasetColumnId, tr: Translate): string | number {
  return column === 'tables' ? row.tables : datasetCellValues(row, column, tr)[0];
}

/** What the search bar reads of a row. */
export function datasetSearchTexts(row: DatasetRow, tr: Translate): string[] {
  return [
    row.namespace,
    row.label ?? '',
    row.description ?? '',
    ...(row.datasets ?? []).map((dataset) => dataset.name),
    tr(row.offered ? msg('settings.workspace.datasets.search.offered') : msg('settings.workspace.datasets.search.notOffered')),
    tr(sourceLabel(row)).toLowerCase(),
    row.closed_above ? tr(msg('settings.workspace.datasets.search.closedAbove')) : '',
    row.available ? '' : tr(msg('settings.workspace.datasets.search.gone')),
  ];
}

/** The export's columns, headed in the page's words (`columns.<id>`). */
export const DATASET_EXPORT_COLUMNS = ['namespace', 'tables', 'source', 'offered', 'closedAbove'] as const;

export function datasetExportRow(row: DatasetRow, tr: Translate): string[] {
  const yesNo = (value: boolean) => tr(value ? msg('common.yes') : msg('common.no'));
  return [row.namespace, String(row.tables), tr(sourceLabel(row)), yesNo(row.offered), yesNo(!!row.closed_above)];
}
