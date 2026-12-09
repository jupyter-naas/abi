/**
 * Features › Search above a workspace (#1913), laid out as Settings › Users: one row per search
 * source (a Nexus feature, then a web engine) and whether the offer edited ("<O> offer", the
 * platform's limit on it, or what a new organization starts with) lets its workspaces offer it.
 * A source a policy above closes stays closed: never offered here, still taken back. A workspace's
 * own Search page adds its topics. Pure: the view is `search-sources-offer.tsx`.
 */
import { FEATURE_SCOPES, WEB_ENGINES, webEngineScopeId } from '@/lib/search-scopes';
import type { SettingsColumn } from '@/components/settings/users-table/settings-table';
import type { OfferState } from '@/lib/access-model/workspace-offer';
import type { SearchGroup } from './search-settings-model';

export type SourceRow = {
  /** The source's id: a feature scope (`chat`...) or `web.<engine>`. */
  id: string;
  name: string;
  description: string;
  icon: string;
  group: Exclude<SearchGroup, 'Custom'>;
  type: string;
  offered: boolean;
  /** The nearest policy above that closes it; null when none does. */
  closedBy: string | null;
  editable: boolean;
};

/** Every source, features first then web engines, as the offer `state` holds it. */
export function sourceRows(state: Pick<OfferState, 'offered' | 'editable' | 'search_sources_closed'>): SourceRow[] {
  const offered = new Set(state.offered.search_sources ?? []);
  const closed = state.search_sources_closed ?? {};
  const row = (id: string, rest: Omit<SourceRow, 'id' | 'offered' | 'closedBy' | 'editable'>): SourceRow => {
    const on = offered.has(id);
    const closedBy = closed[id] ?? null;
    return { id, ...rest, offered: on, closedBy, editable: state.editable && (on || closedBy === null) };
  };
  return [
    ...FEATURE_SCOPES.map((scope) =>
      row(scope.id, {
        name: scope.label,
        description: scope.description,
        icon: scope.icon,
        group: 'Workspace',
        type: 'Nexus feature',
      })
    ),
    ...WEB_ENGINES.map((engine) =>
      row(webEngineScopeId(engine.id), {
        name: engine.label,
        description: `${engine.description} — the query leaves Nexus`,
        icon: engine.icon,
        group: 'Web',
        type: 'Web engine',
      })
    ),
  ];
}

/** What a row says under its switch: who closes it above. */
export function sourceNote(row: SourceRow): string | null {
  if (!row.closedBy) return null;
  return row.offered
    ? `Not offered by ${row.closedBy}: no workspace uses it.`
    : `Not offered by ${row.closedBy}: open it there first.`;
}

/** What a batch change sends: each editable row of `keys` not yet `on` (`{source: on}`). */
export function sourceBulkChanges(rows: SourceRow[], keys: Iterable<string>, on: boolean): Record<string, boolean> {
  const picked = new Set(keys);
  return Object.fromEntries(
    rows
      .filter((row) => picked.has(row.id) && row.editable && row.offered !== on && (!on || row.closedBy === null))
      .map((row) => [row.id, on])
  );
}

export type SourceColumnId = 'name' | 'group' | 'type' | 'offered';
export const SOURCE_COLUMNS: SettingsColumn<SourceColumnId>[] = [
  { id: 'name', label: 'Name' },
  { id: 'group', label: 'Group' },
  { id: 'type', label: 'Type' },
  { id: 'offered', label: 'Offered', className: 'w-28' },
];

const offeredLabel = (row: SourceRow) => (row.offered ? 'Offered' : 'Not offered');

/** What a column filter sees of a row. */
export function sourceCellValues(row: SourceRow, column: SourceColumnId): string[] {
  if (column === 'name') return [row.name];
  if (column === 'group') return [row.group];
  if (column === 'type') return [row.type];
  return [offeredLabel(row)];
}

/** Features before web engines, as a workspace's Search. */
export function sourceSortValue(row: SourceRow, column: SourceColumnId): string | number {
  if (column === 'group') return row.group === 'Workspace' ? 0 : 1;
  return sourceCellValues(row, column).join(', ');
}

/** What the search bar reads of a row. */
export function sourceSearchTexts(row: SourceRow): string[] {
  return [row.name, row.id, row.description, row.group, row.type, offeredLabel(row), row.closedBy ? 'closed above' : ''];
}

export const SOURCE_EXPORT_HEADERS = ['Name', 'Id', 'Group', 'Type', 'Offered', 'Closed by'];

export function sourceExportRow(row: SourceRow): string[] {
  return [row.name, row.id, row.group, row.type, row.offered ? 'Yes' : 'No', row.closedBy ?? ''];
}
