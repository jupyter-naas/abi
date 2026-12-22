import { cache } from 'react';
import { nexusInternalApiBase } from '@/lib/internal-api';
import { isLocale, type Locale } from './config';

/**
 * The language a workspace or an organization gives, read by the web server for the first paint
 * (#2186, D4). The server has no session to ask the API with (Nexus AGENTS.md, "Server routes that
 * fetch for a page"), so it reads three small public routes that answer a language code and
 * nothing else:
 *
 *   GET /api/workspaces/<id or slug>/language       its own, else its organization's, else en
 *   GET /api/organizations/<id>/language            always one (en by default)
 *   GET /api/organizations/slug/<slug>/language
 *
 * An unknown workspace or organization reads as `en` (the routes reveal nothing of what exists).
 * Past the timeout, or when the API fails, the answer is null: the page then falls back to the
 * next level, then to English.
 *
 * **The cache.** Next keeps each answer for a minute (`revalidate: 60`), so a page costs the API
 * nothing. Someone who changes a language reloads the page and must see it at once: their browser
 * writes the time of the save in the `nexus-language-saved` cookie, and it goes into the URL as
 * `?v=<time>`. A new time is a new cache key, read from the API; the same time is cached like any
 * other, and an older entry is never served for it. Other people's browsers keep the old language
 * for up to a minute (their next page load after the cache ran out), as the rule says: "others see
 * it at their next page load".
 */
const TIMEOUT_MS = 2000;
// After a failure the next pages go without the answer for this long, so an API that is down
// does not cost every page the whole timeout.
const FAILURE_BACKOFF_MS = 10_000;
let failedAt = 0;

/** The stamp of the cookie, when it is a time (digits only: it goes into a URL). */
export function savedStamp(value: string | null | undefined): string | null {
  return value && /^\d{1,16}$/.test(value) ? value : null;
}

/** The URL of a language route, for a stamp. */
export function languageUrl(path: string, stamp: string | null): string {
  return `${nexusInternalApiBase()}${path}${stamp ? `?v=${stamp}` : ''}`;
}

async function readLanguage(path: string, stamp: string | null): Promise<Locale | null> {
  if (Date.now() - failedAt < FAILURE_BACKOFF_MS) return null;
  try {
    const res = await fetch(languageUrl(path, stamp), {
      next: { revalidate: 60 },
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
    if (!res.ok) throw new Error(`language ${res.status}`);
    const { language } = (await res.json()) as { language?: unknown };
    return isLocale(language) ? language : null;
  } catch {
    failedAt = Date.now();
    return null;
  }
}

/** For tests: forget a failure. */
export function resetLanguageBackoff(): void {
  failedAt = 0;
}

// One read per request (a fetch with an abort signal is not deduplicated by Next).
export const workspaceLanguage = cache((workspace: string, stamp: string | null) =>
  readLanguage(`/api/workspaces/${encodeURIComponent(workspace)}/language`, stamp)
);

export const organizationLanguage = cache((by: 'id' | 'slug', key: string, stamp: string | null) =>
  readLanguage(
    by === 'slug'
      ? `/api/organizations/slug/${encodeURIComponent(key)}/language`
      : `/api/organizations/${encodeURIComponent(key)}/language`,
    stamp
  )
);
