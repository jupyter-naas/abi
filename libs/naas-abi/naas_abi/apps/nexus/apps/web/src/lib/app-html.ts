/**
 * Bundled Nexus apps are served from /app-html/ on the API (proxied
 * same-origin via Caddy). Access requires the caller's own credential (there
 * is no shared deployment key):
 *   - logged-in session: mint a scoped JWT via POST /apps/access-token
 *   - email share links: include ``?token=<scoped-jwt>``
 *   - follow-up requests: HttpOnly ``abi_app_html_token`` cookie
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

/** Same flags as the API's CSP sandbox: no allow-same-origin for module code. */
export const REMOTE_APP_SANDBOX = 'allow-scripts allow-forms allow-popups allow-downloads';
const APP_HTML_SANDBOX =
  'allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox allow-presentation allow-downloads';

/** The iframe sandbox for an app: remote module apps never share this origin. */
export function appIframeSandbox(url: string): string {
  return remoteAppParts(url) ? REMOTE_APP_SANDBOX : APP_HTML_SANDBOX;
}

/** Attach ``?token=`` (preserving existing query) for same-origin app HTML. */
export function withAppHtmlAccessToken(url: string, token: string): string {
  if (!url || !token) return url;
  const path = toAppHtmlPath(url) ?? url;
  const hashIndex = path.indexOf('#');
  const withoutHash = hashIndex >= 0 ? path.slice(0, hashIndex) : path;
  const hash = hashIndex >= 0 ? path.slice(hashIndex) : '';
  const join = withoutHash.includes('?') ? '&' : '?';
  return `${withoutHash}${join}token=${encodeURIComponent(token)}${hash}`;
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

/** What the page knows of an app's portal: whether it has a sign-in (`portal_sign_in`). */
export type PortalApp = { id: string; portalSignIn: boolean };

/** The body of `POST /api/apps/sso-token` for an app framed from `url`. */
export type PortalSsoTokenRequest = { workspace_id: string; audience: string; app_id: string };

/**
 * What to ask for the app framed from `url` (after any dev rewrite), or null when it
 * needs no portal sign-in: an app whose portal has none, a bundled or remote app
 * (`/app-html/…`, opened with a link or a grant) or a URL that is no web origin. The audience is the host framed.
 */
export function portalSsoTokenRequest(
  app: PortalApp,
  url: string,
  workspaceId: string,
): PortalSsoTokenRequest | null {
  if (!app.portalSignIn || isBundledAppHtmlUrl(url)) return null;
  const audience = pagesSsoAudience(url);
  if (!audience) return null;
  return { workspace_id: workspaceId, audience, app_id: app.id };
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

/**
 * Where an app opens, before any token: the sign-in page of a portal that has one,
 * else the exact address (`url` after any dev rewrite).
 */
export function appBaseEmbedUrl(app: PortalApp, url: string): string {
  const resolved = resolveAppEmbedUrl(url);
  return portalSsoTokenRequest(app, resolved, '') ? portalPagesSsoEmbedUrl(resolved) : resolved;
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
