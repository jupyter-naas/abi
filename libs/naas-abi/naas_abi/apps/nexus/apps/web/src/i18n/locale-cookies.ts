import {
  isRenderLocale,
  LANGUAGE_COOKIE,
  LANGUAGE_COOKIE_MAX_AGE,
  LANGUAGE_SAVED_COOKIE,
  type RenderLocale,
} from './config';

/**
 * The cookies the server decides a page's language from (`request.ts`), written by the browser:
 * the person's choice (their account's), and the time of the last save at any level (the cache
 * key of the workspace's and organization's language, `scope-language.ts`).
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

function writeCookie(name: string, value: string | null, maxAge: number = LANGUAGE_COOKIE_MAX_AGE): void {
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
  return isRenderLocale(value) ? value : null;
}

/** Keep the person's choice (null: Not set, the workspace's and the organization's apply). Returns whether it changed. */
export function writeLanguageChoice(value: RenderLocale | null): boolean {
  if (readLanguageChoice() === value) return false;
  writeCookie(LANGUAGE_COOKIE, value);
  return true;
}

/**
 * Note that this browser just saved a language (the person's, a workspace's or an organization's):
 * the next page the server renders reads the workspace's and the organization's language past its
 * one-minute cache (`scope-language.ts`).
 */
export function markLanguageSaved(now: number = Date.now()): void {
  writeCookie(LANGUAGE_SAVED_COOKIE, String(now));
}
