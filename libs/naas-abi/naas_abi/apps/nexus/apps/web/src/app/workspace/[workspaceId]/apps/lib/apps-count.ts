import { plural } from '@/components/datasets/datasets-model';
import {
  applyFilters,
  applySearch,
  applySort,
  groupRecords,
  type AppRecord,
  type RecordGroup,
  type ViewConfig,
} from '../components/types';
import { filterByFacets, type AppsFacets } from './apps-facets';

/**
 * What the Apps database shows (#1724): the records left after the sidebar facets,
 * the view's filters and the search, sorted and grouped as the view says.
 */
export function visibleAppGroups(
  records: AppRecord[],
  facets: AppsFacets,
  view: Pick<ViewConfig, 'type' | 'filters' | 'sort' | 'groupBy'>,
  search: string,
): RecordGroup[] {
  const filtered = applySort(applySearch(applyFilters(filterByFacets(records, facets), view.filters), search), view.sort);
  // A board always needs an axis; fall back to module when none is set.
  const groupBy = view.type === 'board' ? view.groupBy ?? 'module' : view.groupBy;
  return groupRecords(filtered, groupBy);
}

/** Distinct apps across the groups: a multi-value group-by can list one app twice. */
export function visibleAppCount(groups: RecordGroup[]): number {
  return new Set(groups.flatMap((g) => g.records.map((r) => r.id))).size;
}

/** The page header's badge, "1 app" / "N apps"; none until the apps have loaded. */
export function appsBadge(count: number, loaded: boolean): string | undefined {
  return loaded ? plural(count, 'app') : undefined;
}
