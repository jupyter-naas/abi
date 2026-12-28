import type { AppRecord, AppsSchema, RecordGroup, ViewConfig } from '../components/types';
import { filterByFacets, type AppsFacets } from './apps-facets';

/**
 * What the Apps database shows (#1724): the records left after the sidebar facets,
 * the view's filters and the search, sorted and grouped as the view says.
 */
export function visibleAppGroups(
  schema: AppsSchema,
  records: AppRecord[],
  facets: AppsFacets,
  view: Pick<ViewConfig, 'type' | 'filters' | 'sort' | 'groupBy'>,
  search: string,
): RecordGroup[] {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
  const filtered = applySort(applySearch(applyFilters(filterByFacets(records, facets), view.filters), search), view.sort);
  // A board always needs an axis; fall back to module when none is set.
  const groupBy = view.type === 'board' ? view.groupBy ?? 'module' : view.groupBy;
  return groupRecords(filtered, groupBy);
}

/** Distinct apps across the groups: a multi-value group-by can list one app twice. */
export function visibleAppCount(groups: RecordGroup[]): number {
  return new Set(groups.flatMap((g) => g.records.map((r) => r.id))).size;
}
