/**
 * Settings › Maps, laid out as Settings › Users: the Feed Layers table (one row per feed, and per
 * deployment feed this workspace may not use) and a feed's Layers table, with their columns
 * (search, sort, filter, export). Pure: the view is `page.tsx`.
 */
import type { SettingsColumn } from '@/components/settings/users-table/settings-table';
import { msg, type Message, type Text } from '@/i18n/message';
import type { WorkspaceFeedLayer } from '@/app/workspace/[workspaceId]/maps/lib/layouts';
import type { FeedSource, FeedVisibilityRow } from '@/app/workspace/[workspaceId]/maps/lib/maps-feed-visibility';
import { accessSummaryText, type MapsAccessItem } from '@/app/workspace/[workspaceId]/maps/lib/permissions-api';

/** Shows a `Text` in the page's language (`useText()`). */
export type ShowText = (text: Text) => string;

/** The Access cell as `MapsAccessCell` shows it, '—' while it is not known. */
export function mapsAccessText(item: MapsAccessItem | undefined, names: ReadonlyMap<string, string>): Text {
  if (!item) return '—';
  if (!item.editable && item.owner) return msg('settings.workspace.maps.access.sharedFrom', { name: names.get(item.owner) ?? item.owner });
  return accessSummaryText(item, names);
}

const FEED_SOURCE_IDS: Record<FeedSource, 'builtin' | 'api' | 'stored' | 'sparql' | 'graph'> = {
  'Built-in': 'builtin',
  'API feed': 'api',
  'Stored feed': 'stored',
  'SPARQL feed': 'sparql',
  Graph: 'graph',
};

/** What a feed is (Built-in, API feed, Stored feed, SPARQL feed, Graph), in the page's language. */
export const feedSourceLabel = (source: FeedSource): Message =>
  msg(`settings.workspace.maps.sources.${FEED_SOURCE_IDS[source]}`);

/** A row of Feed Layers: a feed of the workspace, or a deployment feed it may not use. */
export type MapsFeedEntry = {
  id: string;
  title: string;
  /** '' for a feed this workspace may not use. */
  group: string;
  /** Where its group comes in the list (Custom last); unavailable feeds after every group. */
  groupRank: number;
  source: FeedSource;
  /** null for a feed this workspace may not use. */
  layers: number | null;
  shown: boolean;
  access: Text;
  row: FeedVisibilityRow | null;
  unavailable: MapsAccessItem | null;
};

export function mapsFeedEntries({
  rows,
  unavailable,
  feedIds,
  canEdit,
  find,
  names,
}: {
  /** Feeds in their listed order: by group (Custom last), then by title. */
  rows: readonly FeedVisibilityRow[];
  unavailable: readonly MapsAccessItem[];
  /** Feeds with a record in this workspace (the others are built into Maps). */
  feedIds: ReadonlySet<string>;
  canEdit: boolean;
  find: (itemId: string) => MapsAccessItem | undefined;
  names: ReadonlyMap<string, string>;
}): MapsFeedEntry[] {
  const groups = [...new Set(rows.map((row) => row.group))];
  return [
    ...rows.map((row) => ({
      id: row.id,
      title: row.title,
      group: row.group,
      groupRank: groups.indexOf(row.group),
      source: row.source,
      layers: row.layers,
      shown: row.shown,
      access: !feedIds.has(row.id) ? msg('settings.workspace.maps.access.allWorkspaces') : canEdit ? mapsAccessText(find(row.id), names) : '—',
      row,
      unavailable: null,
    })),
    ...unavailable.map((item) => ({
      id: item.item_id,
      title: item.title,
      group: '',
      groupRank: groups.length,
      source: 'API feed' as FeedSource,
      layers: null,
      shown: false,
      access: mapsAccessText(item, names),
      row: null,
      unavailable: item,
    })),
  ];
}

export type FeedColumnId = 'name' | 'group' | 'layers' | 'access' | 'enabled';
export function feedColumns(text: ShowText): SettingsColumn<FeedColumnId>[] {
  return [
    { id: 'name', label: text(msg('common.name')) },
    { id: 'group', label: text(msg('settings.workspace.maps.columns.group')), className: 'w-44' },
    { id: 'layers', label: text(msg('settings.workspace.maps.columns.layers')), className: 'w-24' },
    { id: 'access', label: text(msg('settings.workspace.maps.columns.access')), className: 'w-44' },
    { id: 'enabled', label: text(msg('common.enabled')), className: 'w-28' },
  ];
}

export const NO_GROUP = msg('settings.workspace.maps.noGroup');

/** What a column filter sees of a row: unavailable feeds are disabled and in no group. */
export function feedCellValues(entry: MapsFeedEntry, column: FeedColumnId, text: ShowText): string[] {
  if (column === 'name') return [entry.title];
  if (column === 'group') return [entry.group || text(NO_GROUP)];
  if (column === 'layers') return [entry.layers === null ? '—' : String(entry.layers)];
  if (column === 'access') return [text(entry.access)];
  return [text(msg(entry.shown ? 'common.enabled' : 'common.disabled'))];
}

/** Groups in their listed order, layers as numbers. */
export function feedSortValue(entry: MapsFeedEntry, column: FeedColumnId, text: ShowText): string | number {
  if (column === 'group') return entry.groupRank;
  if (column === 'layers') return entry.layers ?? -1;
  return feedCellValues(entry, column, text).join(', ');
}

/** What the search bar reads of a row: its name, id, group and source. */
export function feedSearchTexts(entry: MapsFeedEntry, text: ShowText): string[] {
  return [entry.title, entry.id, entry.group, text(feedSourceLabel(entry.source))];
}

export function feedExportHeaders(text: ShowText): string[] {
  return [
    msg('common.name'),
    msg('settings.workspace.maps.columns.id'),
    msg('settings.workspace.maps.columns.group'),
    msg('settings.workspace.maps.columns.source'),
    msg('settings.workspace.maps.columns.layers'),
    msg('settings.workspace.maps.columns.access'),
    msg('common.enabled'),
  ].map(text);
}

export function feedExportRow(entry: MapsFeedEntry, text: ShowText): string[] {
  return [
    entry.title,
    entry.id,
    entry.group,
    text(entry.unavailable ? msg('settings.workspace.maps.notAvailable') : feedSourceLabel(entry.source)),
    entry.layers === null ? '' : String(entry.layers),
    text(entry.access),
    text(msg(entry.shown ? 'common.yes' : 'common.no')),
  ];
}

/** A layer of a feed's Layers table, and whether it is shown in Maps. */
export type MapsLayerEntry = WorkspaceFeedLayer & { shown: boolean };

/** The layers by order, then title. */
export function mapsLayerEntries(layers: readonly WorkspaceFeedLayer[], hidden: readonly string[]): MapsLayerEntry[] {
  return [...layers]
    .sort((a, b) => a.order - b.order || a.title.localeCompare(b.title))
    .map((layer) => ({ ...layer, shown: !hidden.includes(layer.id) }));
}

export type LayerColumnId = 'layer' | 'types' | 'order' | 'color' | 'shown';
export function layerColumns(text: ShowText): SettingsColumn<LayerColumnId>[] {
  return [
    { id: 'layer', label: text(msg('settings.workspace.maps.columns.layer')) },
    { id: 'types', label: text(msg('settings.workspace.maps.columns.types')) },
    { id: 'order', label: text(msg('settings.workspace.maps.columns.order')), className: 'w-24' },
    { id: 'color', label: text(msg('settings.workspace.maps.columns.color')), className: 'w-24' },
    { id: 'shown', label: text(msg('settings.workspace.maps.columns.shown')), className: 'w-24' },
  ];
}

export const EVERY_FEATURE = msg('settings.workspace.maps.everyFeature');

export function layerCellValues(layer: MapsLayerEntry, column: LayerColumnId, text: ShowText): string[] {
  if (column === 'layer') return [layer.title];
  if (column === 'types') return layer.class_labels.length ? layer.class_labels : [text(EVERY_FEATURE)];
  if (column === 'order') return [String(layer.order)];
  if (column === 'color') return [layer.color];
  return [text(msg(layer.shown ? 'settings.workspace.maps.shown' : 'settings.workspace.maps.hidden'))];
}

export function layerSortValue(layer: MapsLayerEntry, column: LayerColumnId, text: ShowText): string | number {
  if (column === 'order') return layer.order;
  return layerCellValues(layer, column, text).join(', ');
}

export function layerSearchTexts(layer: MapsLayerEntry, text: ShowText): string[] {
  return [layer.title, layer.id, ...layer.class_labels, layer.system ? text(msg('settings.workspace.maps.seeded')) : ''];
}
