/**
 * Sidebar Groups / Feeds filters. An empty selection means "all"; the filters
 * only narrow what the sidebar lists, never which layers are on the map.
 */

import { msg, type Text } from '@/i18n/message';
import { groupLayerEntries, type LayoutEntry } from './layouts';
import { DEFAULT_LAYER_GROUP, layerGroupKey, layerGroupText } from './maps-layer-groups';

/** Shows a text in the page's language (`useText()` in the sidebar). */
export type SidebarText = (text: Text) => string;

export interface SidebarFilterOption {
  value: string;
  label: string;
  detail?: string;
}

export interface SidebarFilter {
  /** Group keys (`layerGroupKey`). */
  groups: readonly string[];
  /** Feed ids; a layer outside any feed is its own feed. */
  feeds: readonly string[];
}

/** The feed a sidebar entry belongs to (a plain layer is its own feed). */
export function entryFeedKey(entry: LayoutEntry): string {
  return entry.feedId ?? entry.id;
}

function entryGroupKey(entry: LayoutEntry): string {
  return layerGroupKey(entry.group?.trim() || DEFAULT_LAYER_GROUP);
}

export function sidebarGroupOptions(entries: LayoutEntry[], text: SidebarText): SidebarFilterOption[] {
  return groupLayerEntries(entries).map((group) => ({
    value: group.id,
    label: text(layerGroupText(group.label)),
    detail: text(msg('shell.sidebar.maps.filter.feedCount', { count: new Set(group.entries.map(entryFeedKey)).size })),
  }));
}

/** Feeds sorted by title, limited to the selected groups. */
export function sidebarFeedOptions(
  entries: LayoutEntry[],
  text: SidebarText,
  groups: readonly string[] = [],
): SidebarFilterOption[] {
  const feeds = new Map<string, { label: string; group: string; layers: number }>();
  for (const entry of entries) {
    if (groups.length && !groups.includes(entryGroupKey(entry))) continue;
    const key = entryFeedKey(entry);
    const feed = feeds.get(key);
    if (feed) feed.layers += 1;
    else {
      feeds.set(key, {
        label: entry.feedTitle?.trim() || entry.title,
        group: entry.group?.trim() || DEFAULT_LAYER_GROUP,
        layers: 1,
      });
    }
  }
  return [...feeds.entries()]
    .map(([value, feed]) => ({
      value,
      label: feed.label,
      detail: text(
        msg('shell.sidebar.maps.filter.feedDetail', { group: text(layerGroupText(feed.group)), count: feed.layers }),
      ),
    }))
    .sort((a, b) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }));
}

export function filterSidebarEntries(entries: LayoutEntry[], filter: SidebarFilter): LayoutEntry[] {
  if (!filter.groups.length && !filter.feeds.length) return entries;
  return entries.filter(
    (entry) =>
      (!filter.groups.length || filter.groups.includes(entryGroupKey(entry))) &&
      (!filter.feeds.length || filter.feeds.includes(entryFeedKey(entry))),
  );
}

/** Trigger label: "All groups", the one selected name, or "N groups selected". */
export function sidebarFilterLabel(
  value: readonly string[],
  options: readonly SidebarFilterOption[],
  kind: 'groups' | 'feeds',
  text: SidebarText,
): string {
  if (!value.length) return text(msg(`shell.sidebar.maps.filter.${kind}.all`));
  const named = value.length === 1 ? options.find((option) => option.value === value[0])?.label : undefined;
  return named ?? text(msg(`shell.sidebar.maps.filter.${kind}.selected`, { count: value.length }));
}

export function toggleValue(values: readonly string[], value: string): string[] {
  return values.includes(value) ? values.filter((v) => v !== value) : [...values, value];
}
