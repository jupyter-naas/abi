/**
 * Apps URL helpers. The workspace id in the URL is the source of truth.
 * The app left open is the route's `?open=`: the rail reopens it like any
 * feature's last page (`lib/feature-return-path`), and closing it (Back, "All
 * apps") leaves the list as the page to reopen.
 */

export function appsPath(workspaceId: string, open?: string | null): string {
  const base = `/workspace/${workspaceId}/apps`;
  if (!open) return base;
  return `${base}?open=${encodeURIComponent(open)}`;
}
