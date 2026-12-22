import { type FailureBackoff, fetchPublicJson } from '@/lib/internal-api';
import { CATALOG_LANGUAGES, isLanguageCode, type Language } from './config';

/**
 * What an administrator changed of the languages and texts (Platform settings › Language, #2193),
 * as the web server reads it for every page. Two public routes, for the reason of
 * `scope-language.ts` (the server has no session to ask with), cached the same way:
 *
 *   GET /api/languages                the languages, each with the revision of its edited texts
 *   GET /api/languages/<code>/texts   the texts edited in one
 *
 * A page reads the list (small, kept a minute, read again at once after a save through the
 * `nexus-language-saved` stamp in its address). The texts are read only when the list names a
 * revision this server has not merged yet (`messages.ts`): a platform that changed nothing never
 * asks for them.
 */
export interface PlatformLanguage extends Language {
  /** Added by an administrator: no catalog of its own, it starts from the English texts. */
  added: boolean;
  /** Changes with every save of the language's texts; null while none is edited. */
  revision: string | null;
}

const TIMEOUT_MS = 2000;
const backoff: FailureBackoff = { ms: 10_000, failedAt: 0 };

const shipped: readonly PlatformLanguage[] = CATALOG_LANGUAGES.map((language) => ({
  ...language,
  added: false,
  revision: null,
}));

/** The last list the API gave: kept while it does not answer, so its languages do not vanish. */
let last: readonly PlatformLanguage[] = shipped;

/** For tests: forget a failure and the last answer. */
export function resetPlatformLanguages(): void {
  backoff.failedAt = 0;
  last = shipped;
}

function parseLanguage(entry: unknown): PlatformLanguage | null {
  const { code, name, added, revision } = (entry ?? {}) as Record<string, unknown>;
  if (!isLanguageCode(code) || typeof name !== 'string' || !name) return null;
  return { code, name, added: added === true, revision: typeof revision === 'string' ? revision : null };
}

export async function platformLanguages(stamp: string | null): Promise<readonly PlatformLanguage[]> {
  const body = await fetchPublicJson<{ languages?: unknown }>(`/api/languages${stamp ? `?v=${stamp}` : ''}`, {
    revalidate: 60,
    timeoutMs: TIMEOUT_MS,
    backoff,
  });
  if (!Array.isArray(body?.languages)) return last;
  const read = body.languages.map(parseLanguage).filter((language) => language !== null);
  // The catalogs of this build are always there; an API of another version may list others.
  last = [
    ...shipped.map((language) => read.find(({ code }) => code === language.code) ?? language),
    ...read.filter(({ code }) => !shipped.some((language) => language.code === code)),
  ];
  return last;
}

/** The texts edited in a language, by key; null when the API does not answer. */
export async function editedTexts(code: string, revision: string): Promise<Record<string, string> | null> {
  const body = await fetchPublicJson<{ texts?: Record<string, string> }>(
    `/api/languages/${encodeURIComponent(code)}/texts?v=${encodeURIComponent(revision)}`,
    { revalidate: 60, timeoutMs: TIMEOUT_MS, backoff },
  );
  return body?.texts ?? null;
}
