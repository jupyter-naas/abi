/**
 * The Vectors URLs of a workspace:
 *
 *   /workspace/{id}/vectors                → its collections
 *   /workspace/{id}/vectors/{collection}   → one collection (`?tab=search|info`, Vectors by default)
 */

export interface VectorsRoute {
  isVectorsRoute: boolean;
  collection: string | null;
}

const VECTORS_SEGMENT = /(?:^|\/)vectors(?:\/([^/?#]+))?(?=[/?#]|$)/;

export function parseVectorsRoute(pathname: string | null | undefined): VectorsRoute {
  const match = pathname ? VECTORS_SEGMENT.exec(pathname) : null;
  if (!match) return { isVectorsRoute: false, collection: null };
  let collection = match[1] ?? null;
  if (collection) {
    try {
      collection = decodeURIComponent(collection);
    } catch {
      // A malformed escape: the segment as it is.
    }
  }
  return { isVectorsRoute: true, collection };
}

export function vectorsCatalogPath(workspaceId: string | null): string {
  return workspaceId ? `/workspace/${workspaceId}/vectors` : '/vectors';
}

export function vectorsCollectionPath(workspaceId: string | null, collection: string): string {
  return `${vectorsCatalogPath(workspaceId)}/${encodeURIComponent(collection)}`;
}
