/**
 * The Vectors URLs of a workspace:
 *
 *   /workspace/{id}/vectors                                → its collections
 *   /workspace/{id}/vectors?collection={name}&tab={tab}     → one collection (`tab`: search by default)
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

/** A collection's page, on a tab when one is given (none: the default tab). */
export function vectorsCollectionPath(workspaceId: string | null, collection: string, tab?: string | null): string {
  const query = new URLSearchParams({ [COLLECTION_PARAM]: collection });
  if (tab) query.set(TAB_PARAM, tab);
  return `${vectorsCatalogPath(workspaceId)}?${query.toString()}`;
}
