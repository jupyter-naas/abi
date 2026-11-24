/**
 * The security headers of the web app's pages (#904, G4), set by the edge middleware.
 *
 * Every page gets a Content-Security-Policy with a new nonce per request: a script runs
 * only from this origin or with the nonce (Next puts it on its own scripts, the root
 * layout on its inline ones), so nothing a page shows — an answer, a file, another
 * person's content, a module app — can run script here. Previews of untrusted documents
 * (slides, documents, sheets, an HTML file) run in the preview frame, an opaque origin
 * under a policy of its own (`lib/preview-frame.ts`): they never see the nonce. Pages are never framed (`frame-ancestors 'none'`), and HSTS is sent over https.
 * The headers of every response (nosniff, Referrer-Policy, X-Frame-Options) are in
 * `next.config.js`.
 *
 * What a page may load, from where, and why:
 * - `connect-src`: this origin, the API and its WebSocket (`NEXUS_API_URL`), the public
 *   map feeds the browser reads directly, the PDF viewer's engine and fonts, the
 *   configured Ollama, and `NEXUS_CSP_CONNECT_SRC` (space-separated
 *   origins: an inference server whose health the settings check from the browser).
 *   A cited PDF on another host is not reachable: its panel offers "Open in new tab".
 * - `img-src` and `frame-src`: any `https` source. Images come from identity providers
 *   (avatars), logos, user-added basemaps and search results; frames from module apps,
 *   coding environments and app catalogs, at hosts each deployment chooses. Neither runs
 *   script in this origin.
 * - `style-src` and `font-src`: `'unsafe-inline'` (React style attributes, Leaflet,
 *   Monaco's own style elements, which take no nonce) and any `https` source: a style
 *   runs no script, and the `srcdoc` frames that remain (cover thumbnails, email bodies,
 *   `sandbox=""`) inherit this policy and render CDN stylesheets and icon fonts. Font
 *   stylesheets of a branding are still Google Fonts or Typekit (`lib/branding-values.ts`).
 * - `script-src`: no host but the pinned Monaco build Monaco loads; `'wasm-unsafe-eval'`
 *   for the PDF engine; `'unsafe-eval'` in development only (React Refresh).
 */

import { DEFAULT_API_URLS, resolveApiUrl, resolveEnvironment } from './api-url';
import { PREVIEW_FRAME_PATH } from './preview-frame';

/** The Monaco build `@monaco-editor/loader` loads (its default `paths.vs`). */
const MONACO = 'https://cdn.jsdelivr.net/npm/monaco-editor@0.55.1/';
/** The PDF viewer's engine (`pdfium.wasm`), fallback fonts and stamps. */
const EMBEDPDF = 'https://cdn.jsdelivr.net/npm/@embedpdf/';
/** Feeds the Maps canvases read from the browser (`maps/lib/datasets.ts`). */
const MAP_FEEDS = ['https://earthquake.usgs.gov', 'https://eonet.gsfc.nasa.gov', 'https://api.open-meteo.com'];

export type PolicyInput = {
  nonce: string;
  /** The API's origin (`apiOriginFor`). */
  apiOrigin: string;
  development: boolean;
  /** Whether the page is served over https (default true). */
  https?: boolean;
  /** This page's origin, for the development server's WebSocket. */
  pageOrigin?: string;
  /** More connect-src sources: the configured Ollama, `NEXUS_CSP_CONNECT_SRC`. */
  extraConnect?: string[];
};

function webSocketOrigin(origin: string): string | null {
  if (origin.startsWith('https://')) return `wss://${origin.slice('https://'.length)}`;
  if (origin.startsWith('http://')) return `ws://${origin.slice('http://'.length)}`;
  return null;
}

function unique(values: (string | null | undefined)[]): string[] {
  return [...new Set(values.filter((v): v is string => !!v))];
}

/** The page policy, one directive per `;`. */
export function contentSecurityPolicy(input: PolicyInput): string {
  const https = input.https ?? true;
  const api = input.apiOrigin;
  const insecure = https ? [] : ['http:'];
  const devSocket = input.development && input.pageOrigin ? webSocketOrigin(input.pageOrigin) : null;

  const directives: [string, string[]][] = [
    ['default-src', ["'self'"]],
    [
      'script-src',
      unique([
        "'self'",
        `'nonce-${input.nonce}'`,
        "'wasm-unsafe-eval'",
        input.development ? "'unsafe-eval'" : null,
        MONACO,
      ]),
    ],
    ['style-src', ["'self'", "'unsafe-inline'", 'https:']],
    ['font-src', ["'self'", 'data:', 'https:']],
    ['img-src', unique(["'self'", 'data:', 'blob:', api, 'https:', ...insecure])],
    ['media-src', ["'self'", 'blob:', 'data:']],
    [
      'connect-src',
      unique([
        "'self'",
        api,
        webSocketOrigin(api),
        devSocket,
        'blob:',
        ...MAP_FEEDS,
        EMBEDPDF,
        MONACO,
        ...(input.extraConnect ?? []),
      ]),
    ],
    ['frame-src', unique(["'self'", 'blob:', api, 'https:', ...insecure])],
    ['worker-src', ["'self'", 'blob:']],
    ['manifest-src', ["'self'"]],
    ['object-src', ["'none'"]],
    ['base-uri', ["'self'"]],
    ['form-action', ["'self'"]],
    ['frame-ancestors', ["'none'"]],
  ];
  const policy = directives.map(([name, sources]) => `${name} ${sources.join(' ')}`);
  // Not with an http API (the local API at :9879 behind an https page): upgrading its
  // requests to https would reach nothing.
  if (https && api.startsWith('https:')) policy.push('upgrade-insecure-requests');
  return policy.join('; ');
}

function isLoopbackHost(hostname: string): boolean {
  return (
    hostname === 'localhost' ||
    hostname === '127.0.0.1' ||
    hostname === '[::1]' ||
    hostname.endsWith('.localhost')
  );
}

/** What the page's browser knows of the API: the layout's runtime config and the bundle's env. */
export type ApiSettings = {
  /** `window.__NEXUS_RUNTIME_CONFIG__.apiUrl` (`serverRuntimeConfig().apiUrl`). */
  runtimeUrl?: string;
  /** `NEXT_PUBLIC_API_URL`, built into the bundle. */
  envUrl?: string;
  /** `window.__NEXUS_RUNTIME_CONFIG__.env`. */
  environment?: string;
};

/**
 * The origin of the API the page calls: `lib/api-url.ts` `resolveApiUrl`, the very
 * function `getApiUrl()` runs in the browser, given the page's protocol and host.
 */
export function apiOriginFor(pageOrigin: string, settings: ApiSettings): string {
  const page = new URL(pageOrigin);
  const location = { protocol: page.protocol, hostname: page.hostname };
  const { url } = resolveApiUrl({
    runtimeUrl: settings.runtimeUrl,
    envUrl: settings.envUrl,
    page: location,
    fallback: DEFAULT_API_URLS[resolveEnvironment(settings.environment, location)],
  });
  try {
    return new URL(url).origin;
  } catch {
    return `${page.protocol}//api.${page.hostname}`;
  }
}

/** HSTS for a page served over https to a public host; null otherwise. */
export function strictTransportSecurity(pageOrigin: string): string | null {
  const page = new URL(pageOrigin);
  if (page.protocol !== 'https:' || isLoopbackHost(page.hostname)) return null;
  return 'max-age=31536000';
}

/** A fresh, unguessable nonce (128 bits, base64). */
export function newNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return btoa(String.fromCharCode(...bytes));
}

/** Paths whose responses are pages: the server routes (`/api/*`, `/app-html/*`, the preview frame) set their own headers. */
export function isPagePath(pathname: string): boolean {
  return (
    !pathname.startsWith('/api/') &&
    !pathname.startsWith('/app-html/') &&
    pathname !== PREVIEW_FRAME_PATH
  );
}

/** Origins named in an env value (space- or comma-separated); anything else is dropped. */
export function originsFrom(value: string | undefined): string[] {
  const out: string[] = [];
  for (const item of (value ?? '').split(/[\s,]+/)) {
    if (!item) continue;
    try {
      const url = new URL(item);
      if (['http:', 'https:', 'ws:', 'wss:'].includes(url.protocol)) out.push(url.origin);
    } catch {
      // Not a URL: not a source.
    }
  }
  return out;
}
