import { parseDate, relativeTime, type Formatter } from '@/i18n/format';

/**
 * "Last rebuilt 4 minutes ago": the Knowledge graph and Ontology pages read counts the
 * server computed in the background (the graph read model, #1737), never while the page
 * waits. This says how old they are, in the page's language.
 */

/** "4 minutes ago", "il y a 4 minutes"; null for a missing or unreadable date. */
export function computedAgo(
  format: Formatter,
  iso: string | null | undefined,
  now: number = Date.now(),
): string | null {
  const at = parseDate(iso);
  if (!at) return null;
  // A clock a little ahead of the server's never says "in 3 seconds".
  return relativeTime(format, at.getTime() > now ? now : at, now);
}
