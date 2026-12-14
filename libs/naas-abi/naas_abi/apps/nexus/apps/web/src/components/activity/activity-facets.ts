/**
 * The Events tab's facets: type, service, actor and workspace. Without React.
 *
 * They are the database view's filters (`is` / `is not`), applied by the server: the view's
 * filters become the URL's (`?actor=…&not_service=…`) and the API's query, and the URL's
 * become the view's when a link is opened. A facet keeps the events with any of its `is`
 * values and none of its `is not` ones; facets combine. Their choices come from the server
 * (the frame's summary and the event types), not from the events loaded.
 */
import type { Filter, FilterOperator } from '@/components/database-view/model';
import type { FilterChoice } from '@/components/database-view/view-bar';
import type { EventSummary, EventTypeRow } from './activity-types';

export type FacetKey = 'type' | 'service' | 'actor' | 'workspace';

/** In the URL's order. */
export const FACET_KEYS: FacetKey[] = ['type', 'service', 'actor', 'workspace'];

/** What the server reads: a value is or is not the facet's. */
export const FACET_OPERATORS: FilterOperator[] = ['is', 'is_not'];

export interface FacetValues {
  /** The facet is one of these. */
  any: string[];
  /** It is none of these. */
  none: string[];
}

export type EventFacets = Record<FacetKey, FacetValues>;

export function noFacets(): EventFacets {
  return { type: { any: [], none: [] }, service: { any: [], none: [] }, actor: { any: [], none: [] }, workspace: { any: [], none: [] } };
}

const unique = (values: string[]) => [...new Set(values.map((v) => v.trim()).filter(Boolean))];

/** The facets a query names: `type`, `not_type`, `service`, … (each repeatable). */
export function facetsOfParams(params: URLSearchParams): EventFacets {
  const facets = noFacets();
  for (const key of FACET_KEYS) {
    facets[key] = { any: unique(params.getAll(key)), none: unique(params.getAll(`not_${key}`)) };
  }
  return facets;
}

/** The query parameters of `facets`, in a stable order. */
export function facetParams(facets: EventFacets): [string, string][] {
  const out: [string, string][] = [];
  for (const key of FACET_KEYS) {
    for (const value of facets[key].any) out.push([key, value]);
    for (const value of facets[key].none) out.push([`not_${key}`, value]);
  }
  return out;
}

/** One text per set of facets: two that narrow alike have the same. */
export function facetsKey(facets: EventFacets): string {
  return FACET_KEYS.map((key) => `${key}:${[...facets[key].any].sort().join(',')}!${[...facets[key].none].sort().join(',')}`).join('|');
}

export function hasFacets(facets: EventFacets): boolean {
  return FACET_KEYS.some((key) => facets[key].any.length > 0 || facets[key].none.length > 0);
}

/** `facets` with `key` set to `any` (and nothing excluded). */
export function withFacet(facets: EventFacets, key: FacetKey, any: string[]): EventFacets {
  return { ...facets, [key]: { any: unique(any), none: [] } };
}

const isFacet = (property: string): property is FacetKey => (FACET_KEYS as string[]).includes(property);

/** The facets of a view's filters: its `is` and `is not` values; any other filter is not the server's. */
export function facetsOfFilters(filters: Filter[]): EventFacets {
  const facets = noFacets();
  for (const filter of filters) {
    const value = filter.value.trim();
    if (!value || !isFacet(filter.property)) continue;
    if (filter.operator === 'is') facets[filter.property].any.push(value);
    else if (filter.operator === 'is_not') facets[filter.property].none.push(value);
  }
  for (const key of FACET_KEYS) facets[key] = { any: unique(facets[key].any), none: unique(facets[key].none) };
  return facets;
}

/** A view's filters for `facets` (a link's): one per value. */
export function filtersOfFacets(facets: EventFacets): Filter<FacetKey>[] {
  const filters: Filter<FacetKey>[] = [];
  for (const key of FACET_KEYS) {
    for (const value of facets[key].any) filters.push({ id: `${key}-is-${value}`, property: key, operator: 'is', value });
    for (const value of facets[key].none) filters.push({ id: `${key}-not-${value}`, property: key, operator: 'is_not', value });
  }
  return filters;
}

/** What each facet offers: the types, the services (the types' and the frame's), and the frame's
 *  actors and workspaces, by name when known. */
export function facetChoices(types: EventTypeRow[], summary: EventSummary | null): Record<FacetKey, FilterChoice[]> {
  const byLabel = (a: FilterChoice, b: FilterChoice) => a.label.localeCompare(b.label, undefined, { sensitivity: 'base' });
  const services = unique([...types.map((t) => t.service), ...(summary?.services ?? []).map((s) => s.service)]);
  return {
    type: types.map((t) => ({ value: t.uri, label: t.label })).sort(byLabel),
    service: services.map((s) => ({ value: s, label: s })).sort(byLabel),
    actor: (summary?.facets?.actors ?? []).map((a) => ({ value: a.actor, label: a.name ? `${a.name} (${a.actor})` : a.actor })),
    workspace: (summary?.facets?.workspaces ?? []).map((w) => ({ value: w.workspace, label: w.name ? `${w.name} (${w.workspace})` : w.workspace })),
  };
}
