/**
 * Where a workspace's bare `/graph` opens. No React here: src/middleware.ts calls it, so a
 * load of `/graph` is an HTTP redirect, and `page.tsx` for the request that reaches it.
 *
 * Not a `redirect()` in the page alone (#2231): the workspace's `loading.tsx` streams the shell
 * first, so the page's redirect reached the browser as a client-side `router.replace` fired
 * while the page hydrated, next to the workspace's own navigations (an id for `primary`), and
 * Next's `Router` crashed at times ("Rendered more hooks than during the previous render").
 */

const GRAPH_HOME = /^((?:\/org\/[^/]+)?\/workspace\/[^/]+\/graph)\/?$/;

/** `view` of an old `/graph?view=...` link, and the page that replaced it. */
const VIEW_PAGES = new Map([
  ['create-graph', 'create-graph'],
  ['create-individual', 'create-individual'],
]);

/** The page `<base>/graph` opens for the `view` it was given: a creation page, else the explorer. */
export function graphHomePath(base: string, view?: string | null): string {
  const page = (view && VIEW_PAGES.get(view)) || 'explorer';
  return `${base}/${page}`;
}

/** `[/org/<slug>]/workspace/<id>/graph[/]` → the page it opens (the query is not kept); or null. */
export function graphHomeRedirect(pathname: string, search = ''): string | null {
  const match = GRAPH_HOME.exec(pathname);
  if (!match) return null;
  return graphHomePath(match[1], new URLSearchParams(search).get('view'));
}
