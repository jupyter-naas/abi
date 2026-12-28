import { cache } from 'react';
import { type FailureBackoff, fetchPublicJson } from '@/lib/internal-api';
import { isLanguageCode, type Locale } from './config';

/**
 * The language a workspace or an organization gives, read by the web server for the first paint
 * (#2186, D4). The server has no session to ask the API with (Nexus AGENTS.md, "Server routes that
 * fetch for a page"), so it reads two small public routes that answer a language code and
 * nothing else:
 *
 *   GET /api/workspaces/<id or slug>/language       its own, else its organization's, else en
 *   GET /api/organizations/<id or slug>/language    always one (en by default)
 *
 * An unknown workspace or organization reads as `en` (the routes reveal nothing of what exists).
 * Past the timeout, or when the API fails, the answer is null: the page then falls back to the
 * next level, then to English.
 *
 * **The cache.** Next keeps each answer for a minute (`revalidate: 60`), so a page costs the API
 * nothing. Someone who changes a language reloads the page and must see it at once: their browser
 * writes the time of the save in the `nexus-language-saved` cookie (two minutes, only after a
 * workspace or organization save), and it goes into the URL as `?v=<time>`. A new time is a new cache key, read from the API; the same time is cached like any
 * other, and an older entry is never served for it. Other people's browsers keep the old language
 * for up to a minute (their next page load after the cache ran out), as the rule says: "others see
 * it at their next page load".
 */
const TIMEOUT_MS = 2000;
// After a failure the next pages go without the answer for this long (see `fetchPublicJson`).
const backoff: FailureBackoff = { ms: 10_000, failedAt: 0 };

/** The stamp of the cookie, when it is a time (digits only: it goes into a URL). */
export function savedStamp(value: string | null | undefined): string | null {
  return value && /^\d{1,16}$/.test(value) ? value : null;
}

async function readLanguage(path: string, stamp: string | null): Promise<Locale | null> {
  const body = await fetchPublicJson<{ language?: unknown }>(`${path}${stamp ? `?v=${stamp}` : ''}`, {
    revalidate: 60,
    timeoutMs: TIMEOUT_MS,
    backoff,
  });
  return isLanguageCode(body?.language) ? body.language : null;
}

/** For tests: forget a failure. */
export function resetLanguageBackoff(): void {
  backoff.failedAt = 0;
}

// One read per request (a fetch with an abort signal is not deduplicated by Next).
export const workspaceLanguage = cache((workspace: string, stamp: string | null) =>
  readLanguage(`/api/workspaces/${encodeURIComponent(workspace)}/language`, stamp)
);

export const organizationLanguage = cache((key: string, stamp: string | null) =>
  readLanguage(`/api/organizations/${encodeURIComponent(key)}/language`, stamp)
);
