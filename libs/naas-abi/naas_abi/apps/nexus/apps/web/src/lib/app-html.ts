/**
 * Apps of modules never run on this origin. Each opens on the API origin,
 * sandboxed (an opaque origin: no cookie, no storage, no authority of any
 * origin), under a grant in its URL path:
 *   - a bundled app (``/app-html/<module>/<app>/…`` in the catalog): the page
 *     asks POST /apps/access-token and frames ``<apiBase>/app-module/<grant>/…``
 *     with ``?workspace=<id>``; the app's page sends the grant to the API paths
 *     its manifest declares;
 *   - a remote module's app (``/app-html/remote/…``): POST /apps/remote-grant,
 *     then ``<apiBase>/app-remote/<grant>/…``.
 */

export function isBundledAppHtmlUrl(url: string): boolean {
  if (!url) return false;
  if (url.startsWith('/app-html/')) return true;
  try {
    return new URL(url).pathname.startsWith('/app-html/');
  } catch {
    return false;
  }
}

function toAppHtmlPath(url: string): string | null {
  if (url.startsWith('/app-html/')) return url;
  try {
    const parsed = new URL(url);
    if (parsed.pathname.startsWith('/app-html/')) {
      return `${parsed.pathname}${parsed.search}${parsed.hash}`;
    }
  } catch {
    // Not an absolute URL.
  }
  return null;
}

/**
 * A remote module's app (``/app-html/remote/<module>/<app>/<rest>``). It never
 * loads from this origin: the page asks the API for a grant
 * (POST /apps/remote-grant) and frames ``<apiBase>/app-remote/<grant>/…``,
 * sandboxed, as the app-project preview does.
 */
export type RemoteAppParts = { moduleId: string; app: string; rest: string };

export function remoteAppParts(url: string): RemoteAppParts | null {
  const path = toAppHtmlPath(url);
  if (!path) return null;
  const match = /^\/app-html\/remote\/([^/?#]+)\/([^/?#]+)(?:\/(.*)|([?#].*))?$/.exec(path);
  if (!match) return null;
  return { moduleId: match[1], app: match[2], rest: match[3] ?? match[4] ?? '' };
}

/** ``<apiBase><grant path><rest>``: the grant path ends with ``/``. */
export function remoteAppGrantUrl(apiBase: string, grantPath: string, rest: string): string {
  return `${apiBase.replace(/\/+$/, '')}${grantPath}${rest.replace(/^\/+/, '')}`;
}

/** Reopen a remote app this long before its grant expires... */
const REMOTE_GRANT_RENEW_MARGIN_MS = 60_000;
/** ...but not sooner than this after opening it (a reload loses the page's state)... */
const REMOTE_GRANT_RENEW_FLOOR_MS = 5 * 60_000;

/**
 * When to reopen a remote app under a fresh grant, given the grant's
 * ``expires_in`` (seconds); null when the answer gives none.
 */
export function remoteGrantRenewDelayMs(expiresIn: unknown): number | null {
  const seconds = Number(expiresIn);
  if (!Number.isFinite(seconds) || seconds <= 0) return null;
  // ...except that a grant shorter than the floor (the API allows one minute)
  // is renewed within its first half: later it is already expired.
  const lifetimeMs = seconds * 1000;
  return Math.max(
    lifetimeMs - REMOTE_GRANT_RENEW_MARGIN_MS,
    Math.min(REMOTE_GRANT_RENEW_FLOOR_MS, lifetimeMs / 2),
  );
}

/**
 * A remote app's catalog URL opening it in ``workspaceId`` (``?workspace_id=``):
 * the API grants it there when the app is enabled in it. Other URLs unchanged.
 */
export function withRemoteAppWorkspace(url: string, workspaceId: string): string {
  if (!workspaceId || !remoteAppParts(url)) return url;
  const hashIndex = url.indexOf('#');
  const withoutHash = hashIndex >= 0 ? url.slice(0, hashIndex) : url;
  const hash = hashIndex >= 0 ? url.slice(hashIndex) : '';
  const join = withoutHash.includes('?') ? '&' : '?';
  return `${withoutHash}${join}workspace_id=${encodeURIComponent(workspaceId)}${hash}`;
}

/**
 * Same flags as the API's CSP sandbox: no allow-same-origin (the page would run
 * with an origin's authority) and no allow-popups-to-escape-sandbox.
 */
export const MODULE_APP_SANDBOX = 'allow-scripts allow-forms allow-popups allow-downloads';
export const REMOTE_APP_SANDBOX = MODULE_APP_SANDBOX;
/** A site of its own (a portal): it keeps its own origin, its cookies and storage. */
const EXTERNAL_APP_SANDBOX =
  'allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox allow-presentation allow-downloads';

function isOnOrigin(url: string, origin: string | null): boolean {
  if (!url.startsWith('http://') && !url.startsWith('https://')) return true; // relative: this origin
  if (!origin) return false;
  try {
    return new URL(url).origin === origin;
  } catch {
    return true;
  }
}

/**
 * The iframe sandbox for an app: a module's app (bundled or remote), and
 * anything on this origin, never gets allow-same-origin.
 */
export function appIframeSandbox(
  url: string,
  origin: string | null = typeof window !== 'undefined' ? window.location.origin : null,
): string {
  if (isBundledAppHtmlUrl(url) || isOnOrigin(url, origin)) return MODULE_APP_SANDBOX;
  return EXTERNAL_APP_SANDBOX;
}

/**
 * Where a bundled app opens: ``<apiBase><grantPath>`` (``/app-module/<grant>/…/``,
 * from POST /apps/access-token) and the catalog URL's file below its folder
 * (``pathPrefix``, ``/app-html/<module>/<app>/``), with ``?workspace=``.
 */
export function moduleAppGrantUrl(
  apiBase: string,
  grantPath: string,
  pathPrefix: string,
  url: string,
  workspaceId: string,
): string {
  const path = toAppHtmlPath(url) ?? '';
  const rest = path.startsWith(pathPrefix) ? path.slice(pathPrefix.length) : '';
  const hashIndex = rest.indexOf('#');
  const withoutHash = hashIndex >= 0 ? rest.slice(0, hashIndex) : rest;
  const hash = hashIndex >= 0 ? rest.slice(hashIndex) : '';
  const workspace = workspaceId
    ? `${withoutHash.includes('?') ? '&' : '?'}workspace=${encodeURIComponent(workspaceId)}`
    : '';
  return `${apiBase.replace(/\/+$/, '')}${grantPath}${withoutHash.replace(/^\/+/, '')}${workspace}${hash}`;
}

/**
 * Resolve a catalog app URL for iframe embedding (same-origin path).
 * Callers must append a scoped access token before loading.
 */
export function resolveAppEmbedUrl(url: string): string {
  if (!url) return url;

  const path = toAppHtmlPath(url);
  if (!path) return url;

  return path;
}

/**
 * Same-origin path for opening bundled apps in a new tab.
 * Callers must append a scoped access token before navigating.
 */
export function resolveAppExternalUrl(url: string): string {
  if (!url) return url;
  const path = toAppHtmlPath(url);
  if (path) {
    return path;
  }
  return url;
}

/** Hostname used as the Pages SSO audience (must match the portal host). */
export function pagesSsoAudience(url: string): string | null {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return null;
    return parsed.hostname.toLowerCase() || null;
  } catch {
    return null;
  }
}

/** The body of `POST /api/apps/sso-token` for an app framed from `url`. */
export type PortalSsoTokenRequest = { workspace_id: string; audience: string; app_id: string };

/**
 * What to ask for the app framed from `url` (after any dev rewrite), or null when it
 * needs no portal sign-in: a bundled or remote app (`/app-html/…`, opened with a link
 * or a grant) or a URL that is no web origin. The audience is the host framed.
 */
export function portalSsoTokenRequest(
  appId: string,
  url: string,
  workspaceId: string,
): PortalSsoTokenRequest | null {
  if (isBundledAppHtmlUrl(url)) return null;
  const audience = pagesSsoAudience(url);
  if (!audience) return null;
  return { workspace_id: workspaceId, audience, app_id: appId };
}

/** `id=url` pairs, comma-separated. The first `=` separates the catalog id from the URL. */
export function parseDevAppUrls(raw: string | undefined | null): Record<string, string> {
  const out: Record<string, string> = {};
  if (!raw) return out;
  for (const part of raw.split(',')) {
    const trimmed = part.trim();
    const eq = trimmed.indexOf('=');
    if (eq <= 0) continue;
    const id = trimmed.slice(0, eq).trim();
    const target = trimmed.slice(eq + 1).trim();
    if (!id || !target) continue;
    out[id] = target;
  }
  return out;
}

/**
 * URL Nexus should open for a catalog app while developing.
 * `overrides` (from `NEXUS_DEV_APP_URLS`) win. Anything else keeps `url`.
 * Non-local environments keep `url` so a public Nexus never frames loopback.
 */
export function resolveDevAppUrl(
  appId: string,
  url: string,
  options?: { env?: string; overrides?: Record<string, string> },
): string {
  if ((options?.env ?? 'local') !== 'local') return url;
  const override = options?.overrides?.[appId];
  if (override) return override;
  return url;
}

/** `resolveDevAppUrl` for the catalog URL shown in the Apps embed view. */
export function applyDevAppUrl(
  appId: string,
  url: string,
  options?: { env?: string; overrides?: Record<string, string> },
): string {
  return resolveDevAppUrl(appId, url, options);
}

/** Open the portal login page so the SSO handshake runs before protected HTML. */
export function portalPagesSsoEmbedUrl(url: string): string {
  if (!url) return url;
  try {
    const parsed = new URL(url);
    const path = parsed.pathname.replace(/\/+$/, '') || '/';
    if (path === '/' || path === '') {
      parsed.pathname = '/login.html';
    }
    return parsed.href;
  } catch {
    return url;
  }
}

/** Attach ``?sso=`` for a Cloudflare Pages portal handshake. */
export function withPagesSsoToken(url: string, token: string): string {
  if (!url || !token) return url;
  const hashIndex = url.indexOf('#');
  const withoutHash = hashIndex >= 0 ? url.slice(0, hashIndex) : url;
  const hash = hashIndex >= 0 ? url.slice(hashIndex) : '';
  const join = withoutHash.includes('?') ? '&' : '?';
  return `${withoutHash}${join}sso=${encodeURIComponent(token)}${hash}`;
}
