/**
 * Whether a URL is on the API's origin, by parsed origins (scheme, host and
 * port), never by string prefix: `https://api.host.attacker.example` starts
 * with `https://api.host` and is another site.
 *
 * Only a URL of the API may carry the session (`credentials: 'include'`) and
 * its CSRF token, or be read as one of the API's files.
 */

function currentHref(): string | undefined {
  return typeof window !== 'undefined' ? window.location?.href || undefined : undefined;
}

function parse(url: string, base?: string): URL | null {
  try {
    return new URL(url, base);
  } catch {
    return null;
  }
}

function isHttp(url: URL): boolean {
  return url.protocol === 'https:' || url.protocol === 'http:';
}

/** The API base as an absolute URL ending in `/`; a relative API base is on this page's origin. */
export function apiBaseUrl(apiBase: string, here: string | undefined = currentHref()): string | null {
  const base = parse(apiBase || '/', here);
  if (!base || !isHttp(base)) return null;
  return base.href.endsWith('/') ? base.href : `${base.href}/`;
}

/** The API's origin; a relative API base is this page's origin. */
export function apiOrigin(apiBase: string, here: string | undefined = currentHref()): string | null {
  const base = apiBaseUrl(apiBase, here);
  return base ? new URL(base).origin : null;
}

/** Whether `url` (absolute, or a path under the API base) is on the API's origin. */
export function isApiUrl(url: string, apiBase: string, here: string | undefined = currentHref()): boolean {
  const origin = apiOrigin(apiBase, here);
  if (!origin) return false;
  const target = parse(url, `${origin}/`);
  return Boolean(target && isHttp(target) && target.origin === origin);
}
