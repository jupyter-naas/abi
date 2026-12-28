/**
 * Features › Search above a workspace (#1913), laid out as Settings › Users: one row per search
 * source (a Nexus feature, then a web engine) and whether the offer edited ("<O> access", or what
 * a new organization starts with) lets its workspaces offer it.
 * A source a policy above closes stays closed: never offered here, still taken back. A workspace's
 * own Search page adds its topics. Pure: the view is `search-sources-offer.tsx`.
 */
import { FEATURE_SCOPES, WEB_ENGINES, scopeGroupLabel, webEngineScopeId } from '@/lib/search-scopes';
import type { SettingsColumn } from '@/components/settings/users-table/settings-table';
import { msg, type Message, type Text } from '@/i18n/message';
import type { OfferState } from '@/lib/access-model/workspace-offer';
import { entryTypeLabel, type SearchGroup, type ShowText } from './search-settings-model';

export type SourceRow = {
  /** The source's id: a feature scope (`chat`...) or `web.<engine>`. */
  id: string;
  name: Text;
  /** What it reads (`sourceDescription` adds, for a web engine, that the query leaves Nexus). */
  description: Text;
  icon: string;
  group: Exclude<SearchGroup, 'topic'>;
  type: 'feature' | 'engine';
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
        group: 'feature',
        type: 'feature',
      })
    ),
    ...WEB_ENGINES.map((engine) =>
      row(webEngineScopeId(engine.id), {
        name: engine.label,
        description: engine.description,
        icon: engine.icon,
        group: 'web',
        type: 'engine',
      })
    ),
  ];
}

/** What a row says under its name: a web engine sends the query outside Nexus. */
export function sourceDescription(row: SourceRow, text: ShowText): string {
  const description = text(row.description);
  return row.type === 'engine' ? text(msg('settings.workspace.search.leavesNexus', { description })) : description;
}

/** What a row says under its switch: who closes it above. */
export function sourceNote(row: SourceRow): Message | null {
  if (!row.closedBy) return null;
  const values = { policy: row.closedBy };
  return row.offered
    ? msg('settings.workspace.search.sourcesOffer.closedOffered', values)
    : msg('settings.workspace.search.sourcesOffer.closed', values);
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
export function sourceColumns(text: ShowText): SettingsColumn<SourceColumnId>[] {
  return [
    { id: 'name', label: text(msg('common.name')) },
    { id: 'group', label: text(msg('settings.workspace.search.columns.group')) },
    { id: 'type', label: text(msg('common.type')) },
    { id: 'offered', label: text(msg('settings.workspace.search.sourcesOffer.columns.offered')), className: 'w-28' },
  ];
}

const offeredLabel = (row: SourceRow) =>
  row.offered ? msg('settings.workspace.search.sourcesOffer.offered') : msg('settings.workspace.search.sourcesOffer.notOffered');

/** What a column filter sees of a row. */
export function sourceCellValues(row: SourceRow, column: SourceColumnId, text: ShowText): string[] {
  if (column === 'name') return [text(row.name)];
  if (column === 'group') return [text(scopeGroupLabel(row.group))];
  if (column === 'type') return [text(entryTypeLabel(row.type))];
  return [text(offeredLabel(row))];
}

/** Features before web engines, as a workspace's Search. */
export function sourceSortValue(row: SourceRow, column: SourceColumnId, text: ShowText): string | number {
  if (column === 'group') return row.group === 'feature' ? 0 : 1;
  return sourceCellValues(row, column, text).join(', ');
}

/** What the search bar reads of a row. */
export function sourceSearchTexts(row: SourceRow, text: ShowText): string[] {
  return [
    text(row.name),
    row.id,
    sourceDescription(row, text),
    text(scopeGroupLabel(row.group)),
    text(entryTypeLabel(row.type)),
    text(offeredLabel(row)),
    row.closedBy ? text(msg('settings.workspace.search.sourcesOffer.closedAbove')) : '',
  ];
}

export function sourceExportHeaders(text: ShowText): string[] {
  return [
    msg('common.name'),
    msg('settings.workspace.search.columns.id'),
    msg('settings.workspace.search.columns.group'),
    msg('common.type'),
    msg('settings.workspace.search.sourcesOffer.columns.offered'),
    msg('settings.workspace.search.sourcesOffer.columns.closedBy'),
  ].map(text);
}

export function sourceExportRow(row: SourceRow, text: ShowText): string[] {
  return [
    text(row.name),
    row.id,
    text(scopeGroupLabel(row.group)),
    text(entryTypeLabel(row.type)),
    text(msg(row.offered ? 'common.yes' : 'common.no')),
    row.closedBy ?? '',
  ];
}
