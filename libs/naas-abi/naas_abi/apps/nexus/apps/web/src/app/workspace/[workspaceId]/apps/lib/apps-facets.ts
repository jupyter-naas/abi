import type { AppRecord } from '../components/types';

/**
 * The Apps sidebar's pickers (#1661): the manifest's category and the app's module.
 * The selection lives in the URL (`?category=…&module=…`, repeated), so the sidebar
 * and the gallery read the same one and a link keeps it.
 */
export type AppsFacetKey = 'category' | 'module';
export type AppsFacets = Record<AppsFacetKey, string[]>;
export type AppsFacetOption = { value: string; label: string; detail?: string; title?: string };

export const APPS_FACET_KEYS: AppsFacetKey[] = ['category', 'module'];

type ParamsLike = { getAll(name: string): string[] } | null | undefined;

export function parseAppsFacets(params: ParamsLike): AppsFacets {
  const read = (key: AppsFacetKey) =>
    [...new Set((params?.getAll(key) ?? []).map((v) => v.trim()).filter(Boolean))];
  return { category: read('category'), module: read('module') };
}

export function hasAppsFacets(facets: AppsFacets): boolean {
  return facets.category.length > 0 || facets.module.length > 0;
}

/** A module's value is its path (unique); external apps have none. */
function facetValue(record: AppRecord, key: AppsFacetKey): string {
  return key === 'category' ? record.category : record.modulePath;
}

/** Records in every selected facet (an empty facet keeps everything). */
export function filterByFacets(records: AppRecord[], facets: AppsFacets): AppRecord[] {
  return records.filter((record) =>
    APPS_FACET_KEYS.every((key) => !facets[key].length || facets[key].includes(facetValue(record, key))),
  );
}

const byLabel = (a: AppsFacetOption, b: AppsFacetOption) =>
  a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }) || a.value.localeCompare(b.value);

/**
 * The options of each picker, from the apps that exist, with how many apps each holds.
 * Values selected in the URL but absent from the list stay pickable, so they can be cleared.
 */
export function appsFacetOptions(
  records: AppRecord[],
  facets: AppsFacets = { category: [], module: [] },
): Record<AppsFacetKey, AppsFacetOption[]> {
  const categories = new Map<string, number>();
  const modules = new Map<string, { name: string; count: number }>();
  for (const record of records) {
    if (record.category) categories.set(record.category, (categories.get(record.category) ?? 0) + 1);
    if (record.modulePath) {
      const entry = modules.get(record.modulePath) ?? { name: record.module || record.modulePath, count: 0 };
      entry.count += 1;
      modules.set(record.modulePath, entry);
    }
  }
  for (const value of facets.category) if (!categories.has(value)) categories.set(value, 0);
  for (const value of facets.module) {
    if (!modules.has(value)) modules.set(value, { name: value.split('.').pop() || value, count: 0 });
  }
  const count = (n: number) => `${n} ${n === 1 ? 'app' : 'apps'}`;
  return {
    category: [...categories].map(([value, n]) => ({ value, label: value, detail: count(n) })).sort(byLabel),
    module: [...modules]
      .map(([value, { name, count: n }]) => ({ value, label: name, detail: count(n), title: value }))
      .sort(byLabel),
  };
}

/** "All categories", the one selected value's name, or "3 modules". */
export function appsFacetLabel(key: AppsFacetKey, selected: string[], options: AppsFacetOption[]): string {
  const noun = key === 'category' ? 'categories' : 'modules';
  if (!selected.length) return `All ${noun}`;
  if (selected.length > 1) return `${selected.length} ${noun}`;
  return options.find((o) => o.value === selected[0])?.label ?? selected[0];
}

/** `query` with `key` set to `values` (other parameters, e.g. ?open=, untouched). */
export function withAppsFacet(query: string, key: AppsFacetKey, values: string[]): string {
  const params = new URLSearchParams(query);
  params.delete(key);
  for (const value of values) params.append(key, value);
  return params.toString();
}

/** `value` added to or removed from `selected`. */
export function toggleValue(selected: string[], value: string): string[] {
  return selected.includes(value) ? selected.filter((v) => v !== value) : [...selected, value];
}

/** The sidebar's search: name, description, category or module. */
export function matchesAppsSearch(record: AppRecord, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return [record.name, record.description, record.category, record.module, record.modulePath]
    .some((text) => (text || '').toLowerCase().includes(needle));
}

/** `path` with the facets appended (opening or closing an app keeps the selection). */
export function withAppsFacets(path: string, facets: AppsFacets): string {
  let query = '';
  for (const key of APPS_FACET_KEYS) query = withAppsFacet(query, key, facets[key]);
  if (!query) return path;
  return `${path}${path.includes('?') ? '&' : '?'}${query}`;
}

/** The Apps sidebar's list (#1663): one alphabetical list, or grouped by module. */
export type AppsSidebarLayout = 'alphabetical' | 'modules';
export const APPS_SIDEBAR_LAYOUTS: { value: AppsSidebarLayout; label: string }[] = [
  { value: 'alphabetical', label: 'A–Z' },
  { value: 'modules', label: 'Modules' },
];
/** Where the choice is remembered, per browser. */
export const APPS_SIDEBAR_LAYOUT_KEY = 'nexus.apps.sidebarLayout';

export function parseAppsSidebarLayout(value: string | null | undefined): AppsSidebarLayout {
  return value === 'modules' ? 'modules' : 'alphabetical';
}

export type AppsModuleGroup = { key: string; label: string; title?: string; records: AppRecord[] };

/** The external apps' group: they have no module. */
export const EXTERNAL_GROUP_KEY = '__external__';

const byName = (a: AppRecord, b: AppRecord) =>
  a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }) || a.id.localeCompare(b.id);

/**
 * The records under their module (by module path, headed by the module's name), groups by
 * name and apps by name; the external apps last, under « External ».
 */
export function groupAppsByModule(records: AppRecord[]): AppsModuleGroup[] {
  const groups = new Map<string, AppsModuleGroup>();
  for (const record of records) {
    const key = record.modulePath || EXTERNAL_GROUP_KEY;
    let group = groups.get(key);
    if (!group) {
      group = key === EXTERNAL_GROUP_KEY
        ? { key, label: 'External', records: [] }
        : { key, label: record.module || key.split('.').pop() || key, title: key, records: [] };
      groups.set(key, group);
    }
    group.records.push(record);
  }
  return [...groups.values()]
    .map((group) => ({ ...group, records: [...group.records].sort(byName) }))
    .sort((a, b) => {
      if (a.key === EXTERNAL_GROUP_KEY || b.key === EXTERNAL_GROUP_KEY) {
        return Number(a.key === EXTERNAL_GROUP_KEY) - Number(b.key === EXTERNAL_GROUP_KEY);
      }
      return a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }) || a.key.localeCompare(b.key);
    });
}
