/**
 * "Counts computed N min ago": the Knowledge graph and Ontology pages read counts the
 * server computed in the background (the graph read model, #1737), never while the page
 * waits. This says how old they are.
 */

/** "just now", "4 min ago", "3 h ago", "2 days ago"; null for a missing or unreadable date. */
export function computedAgo(iso: string | null | undefined, now: number = Date.now()): string | null {
  if (!iso) return null;
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return null;
  const minutes = Math.floor(Math.max(0, now - at) / 60_000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  return `${days} ${days === 1 ? 'day' : 'days'} ago`;
}

/** The status line under a page's header, or null when there is nothing to say. */
export function computedNote(iso: string | null | undefined, now: number = Date.now()): string | null {
  const ago = computedAgo(iso, now);
  return ago ? `Counts computed ${ago}` : null;
}
