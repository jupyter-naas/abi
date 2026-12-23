/**
 * Where a workspace's bare `/graph` opens. src/middleware.ts answers it with an HTTP redirect:
 * a `redirect()` in the page reached the browser as a client `router.replace` while the page
 * hydrated, and at times crashed Next's Router (#2231).
 */

const GRAPH_HOME = /^((?:\/org\/[^/]+)?\/workspace\/[^/]+\/graph)\/?$/;

/** The `view` of an old `/graph?view=...` link that names its own page. */
const VIEW_PAGES = new Set(['create-graph', 'create-individual']);

/** The page `<base>/graph` opens for the `view` it was given: a creation page, else the explorer. */
export function graphHomePath(base: string, view?: string | null): string {
  const page = view && VIEW_PAGES.has(view) ? view : 'explorer';
  return `${base}/${page}`;
}

/** `[/org/<slug>]/workspace/<id>/graph[/]` → the page it opens (the query is not kept); or null. */
export function graphHomeRedirect(pathname: string, search = ''): string | null {
  const match = GRAPH_HOME.exec(pathname);
  if (!match) return null;
  return graphHomePath(match[1], new URLSearchParams(search).get('view'));
}
