import {
  isLocale,
  isRenderLocale,
  LANGUAGE_COOKIE,
  LANGUAGE_COOKIE_MAX_AGE,
  ORG_LANGUAGE_COOKIE,
  type Locale,
  type RenderLocale,
} from './config';

/**
 * The cookies the server decides a page's language from (`request.ts`), written by the browser:
 * the person's choice (their account's, on every path) and their workspace's organization default
 * (on that workspace's path only). After a write, `LOCALE_INPUTS_CHANGED` tells `LocaleSync`.
 */
export const LOCALE_INPUTS_CHANGED = 'nexus-locale-inputs-changed';

function readCookie(name: string): string | null {
  if (typeof document === 'undefined') return null;
  const prefix = `${name}=`;
  for (const part of document.cookie.split(';')) {
    const cookie = part.trim();
    if (cookie.startsWith(prefix)) return decodeURIComponent(cookie.slice(prefix.length));
  }
  return null;
}

function writeCookie(name: string, value: string | null, path: string): void {
  if (typeof document === 'undefined') return;
  const secure = window.location.protocol === 'https:' ? '; Secure' : '';
  document.cookie =
    value === null
      ? `${name}=; Path=${path}; Max-Age=0; SameSite=Lax${secure}`
      : `${name}=${encodeURIComponent(value)}; Path=${path}; Max-Age=${LANGUAGE_COOKIE_MAX_AGE}; SameSite=Lax${secure}`;
}

function announce(): void {
  if (typeof window !== 'undefined') window.dispatchEvent(new Event(LOCALE_INPUTS_CHANGED));
}

/** The person's choice as this browser holds it (the pseudo-language included, in development). */
export function readLanguageChoice(): RenderLocale | null {
  const value = readCookie(LANGUAGE_COOKIE);
  return isRenderLocale(value) ? value : null;
}

/** Keep the person's choice (null: none, the defaults apply). Returns whether it changed. */
export function writeLanguageChoice(value: RenderLocale | null): boolean {
  if (readLanguageChoice() === value) return false;
  writeCookie(LANGUAGE_COOKIE, value, '/');
  announce();
  return true;
}

/** The organization default the browser sends on this page's path, if any. */
export function readOrganizationLanguage(): Locale | null {
  const value = readCookie(ORG_LANGUAGE_COOKIE);
  return isLocale(value) ? value : null;
}

/**
 * The workspace part of a path, as the browser shows it: `/workspace/<id>` or
 * `/org/<slug>/workspace/<id>`. Null outside a workspace.
 */
export function workspaceBasePath(pathname: string): string | null {
  return /^(?:\/org\/[^/]+)?\/workspace\/[^/?#]+/.exec(pathname)?.[0] ?? null;
}

/**
 * Keep the workspace's organization default on the workspace's own path, so the server applies it
 * inside the workspace only (D4). Null clears it. Returns whether it changed.
 */
export function writeOrganizationLanguage(pathname: string, value: Locale | null): boolean {
  const base = workspaceBasePath(pathname);
  if (!base) return false;
  if (readOrganizationLanguage() === value) return false;
  writeCookie(ORG_LANGUAGE_COOKIE, value, base);
  announce();
  return true;
}
