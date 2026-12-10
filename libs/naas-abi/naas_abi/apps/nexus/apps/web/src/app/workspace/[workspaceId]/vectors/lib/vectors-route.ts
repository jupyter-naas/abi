/**
 * The Vectors URLs of a workspace:
 *
 *   /workspace/{id}/vectors                                → its collections
 *   /workspace/{id}/vectors?collection={name}&tab={tab}     → one collection (`tab`: search by default)
 *   …&tab=search&query={text}&mode=keyword                  → its search, run on opening (`mode`:
 *                                                            semantic by default)
 *
 * The collection is a query parameter. A path of the first version, `/vectors/{name}`, still
 * reads as that collection: its page redirects to the parameter.
 */

export interface VectorsRoute {
  isVectorsRoute: boolean;
  collection: string | null;
}

export const COLLECTION_PARAM = 'collection';
export const TAB_PARAM = 'tab';
export const QUERY_PARAM = 'query';
export const MODE_PARAM = 'mode';

/** A search a collection's URL holds: its text and, Keyword, its mode. */
export interface SearchInUrl {
  text: string;
  mode: 'semantic' | 'keyword';
}

/** The search of a collection's URL, none without a `query`. */
export function searchInUrl(search: Pick<URLSearchParams, 'get'> | null | undefined): SearchInUrl | null {
  const text = search?.get(QUERY_PARAM)?.trim();
  if (!text) return null;
  return { text, mode: search?.get(MODE_PARAM) === 'keyword' ? 'keyword' : 'semantic' };
}

const VECTORS_SEGMENT = /(?:^|\/)vectors(?:\/([^/?#]+))?(?=[/?#]|$)/;

type Search = string | Pick<URLSearchParams, 'get'> | null | undefined;

function decoded(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    // A malformed escape: the segment as it is.
    return segment;
  }
}

function paramsOf(search: Search, pathname: string): Pick<URLSearchParams, 'get'> {
  if (search && typeof search !== 'string') return search;
  const text = typeof search === 'string' ? search : pathname.includes('?') ? pathname.slice(pathname.indexOf('?')) : '';
  return new URLSearchParams(text.startsWith('?') ? text.slice(1) : text);
}

/** The route of a path (its query, or `search`, holding the collection). */
export function parseVectorsRoute(pathname: string | null | undefined, search?: Search): VectorsRoute {
  const match = pathname ? VECTORS_SEGMENT.exec(pathname) : null;
  if (!match || !pathname) return { isVectorsRoute: false, collection: null };
  const named = paramsOf(search, pathname).get(COLLECTION_PARAM)?.trim();
  if (named) return { isVectorsRoute: true, collection: named };
  return { isVectorsRoute: true, collection: match[1] ? decoded(match[1]) : null };
}

export function vectorsCatalogPath(workspaceId: string | null): string {
  return workspaceId ? `/workspace/${workspaceId}/vectors` : '/vectors';
}

/** A collection's page, on a tab when one is given (none: the default tab), with a search. */
export function vectorsCollectionPath(
  workspaceId: string | null,
  collection: string,
  tab?: string | null,
  search?: SearchInUrl | null,
): string {
  const query = new URLSearchParams({ [COLLECTION_PARAM]: collection });
  if (tab) query.set(TAB_PARAM, tab);
  if (search?.text.trim()) {
    query.set(QUERY_PARAM, search.text.trim());
    if (search.mode === 'keyword') query.set(MODE_PARAM, 'keyword');
  }
  return `${vectorsCatalogPath(workspaceId)}?${query.toString()}`;
}
