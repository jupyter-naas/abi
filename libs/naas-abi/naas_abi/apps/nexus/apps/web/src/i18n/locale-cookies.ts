import {
  isLanguageChoice,
  LANGUAGE_COOKIE,
  LANGUAGE_COOKIE_MAX_AGE,
  LANGUAGE_SAVED_COOKIE,
  LANGUAGE_SAVED_MAX_AGE,
  type RenderLocale,
} from './config';

/**
 * The cookies the server decides a page's language from (`request.ts`), written by the browser:
 * the person's choice (their account's), and the time of the last workspace or organization save
 * (the cache key of their language, `scope-language.ts`).
 */

function readCookie(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const prefix = `${name}=`;
  for (const part of document.cookie.split(';')) {
    const cookie = part.trim();
    if (cookie.startsWith(prefix)) return decodeURIComponent(cookie.slice(prefix.length));
  }
  return null;
}

function writeCookie(name: string, value: string | null, maxAge: number): void {
  if (typeof document === 'undefined') return;
  const secure = window.location.protocol === 'https:' ? '; Secure' : '';
  document.cookie =
    value === null
      ? `${name}=; Path=/; Max-Age=0; SameSite=Lax${secure}`
      : `${name}=${encodeURIComponent(value)}; Path=/; Max-Age=${maxAge}; SameSite=Lax${secure}`;
}

/** The person's choice as this browser holds it (the pseudo-language included, in development). */
export function readLanguageChoice(): RenderLocale | null {
  const value = readCookie(LANGUAGE_COOKIE);
  return isLanguageChoice(value) ? value : null;
}

/** Keep the person's choice (null: Not set, the workspace's and the organization's apply). Returns whether it changed. */
export function writeLanguageChoice(value: RenderLocale | null): boolean {
  if (readLanguageChoice() === value) return false;
  writeCookie(LANGUAGE_COOKIE, value, LANGUAGE_COOKIE_MAX_AGE);
  return true;
}

/**
 * Note that this browser just saved a workspace's or an organization's language: the next page
 * the server renders reads it past its one-minute cache (`scope-language.ts`). The note lives two
 * minutes, two revalidate windows, then it is gone and the cache key is the shared one again.
 */
export function markLanguageSaved(now: number = Date.now()): void {
  writeCookie(LANGUAGE_SAVED_COOKIE, String(now), LANGUAGE_SAVED_MAX_AGE);
}
