/**
 * Which API URL a page uses, as a pure function of what the page knows.
 *
 * The browser resolves it in `lib/config.ts` (`getApiUrl`), and the edge middleware
 * resolves it again for the page's Content-Security-Policy (`lib/security-headers.ts`):
 * both call `resolveApiUrl`, so the policy always allows the API the page calls (#904,
 * G4). It has no access to `window`: the page's protocol and host are given.
 */

export type Environment = 'local' | 'cloudflare' | 'staging';

export const ENVIRONMENTS: readonly Environment[] = ['local', 'cloudflare', 'staging'];

/** The API each environment falls back to when nothing else says. */
export const DEFAULT_API_URLS: Record<Environment, string> = {
  local: 'http://localhost:9879',
  cloudflare: 'https://api.nexus.naas.ai',
  staging: 'https://api.staging.nexus.naas.ai',
};

export type PageLocation = { protocol: string; hostname: string };

export type ApiUrlInputs = {
  /** `window.__NEXUS_RUNTIME_CONFIG__.apiUrl`: the server's `NEXUS_API_URL || NEXT_PUBLIC_API_URL`. */
  runtimeUrl?: string | null;
  /**
   * The API URL of the environment: in the browser `NEXT_PUBLIC_API_URL` as the bundle
   * was built with it (`NEXUS_API_URL` is not in a browser bundle).
   */
  envUrl?: string | null;
  /** The page's location; none outside a browser. */
  page?: PageLocation | null;
  /** The environment's API (`DEFAULT_API_URLS`). */
  fallback: string;
};

/** True when the page is served from a public host (not loopback / *.localhost). */
export function isPublicHost(hostname: string): boolean {
  return hostname !== 'localhost' && hostname !== '127.0.0.1' && !hostname.endsWith('.localhost');
}

/** The environment a page runs in: the configured one, else `cloudflare` on a public host, else `local`. */
export function resolveEnvironment(value: string | null | undefined, page?: PageLocation | null): Environment {
  if (value && (ENVIRONMENTS as readonly string[]).includes(value)) return value as Environment;
  if (page && isPublicHost(page.hostname)) return 'cloudflare';
  return 'local';
}

/** BOB/Caddy local compose serves the API at api.localhost, not api.<web-host>. */
function localComposeApiUrl(page?: PageLocation | null): string | null {
  if (!page) return null;
  const { protocol, hostname } = page;
  if (!hostname.endsWith('.localhost') || hostname === 'api.localhost') return null;
  return `${protocol}//api.localhost`;
}

function isLoopbackAbiUrl(url: string): boolean {
  return /^https?:\/\/(localhost|127\.0\.0\.1):9879\/?$/i.test(url.trim());
}

/**
 * On an https page, the local API at :9879 is mixed content (it surfaces as
 * "TypeError: Failed to fetch"): prefer the built-in API URL when it is not
 * loopback, else the Caddy API host (https://api.localhost).
 */
function avoidHttpsMixedContentLoopback(resolved: string, inputs: ApiUrlInputs): string {
  if (inputs.page?.protocol !== 'https:' || !isLoopbackAbiUrl(resolved)) return resolved;
  const envUrl = inputs.envUrl;
  if (envUrl && !isLoopbackAbiUrl(envUrl)) return envUrl;
  return localComposeApiUrl(inputs.page) ?? resolved;
}

export type ResolvedApiUrl = {
  url: string;
  /** No URL was configured: the API host was derived from the public page host. */
  derivedFromPublicHost: boolean;
};

/** The API URL a page calls. */
export function resolveApiUrl(inputs: ApiUrlInputs): ResolvedApiUrl {
  const done = (url: string, derivedFromPublicHost = false): ResolvedApiUrl => ({
    url: avoidHttpsMixedContentLoopback(url, inputs),
    derivedFromPublicHost,
  });
  if (inputs.runtimeUrl) return done(inputs.runtimeUrl);
  if (inputs.envUrl) return done(inputs.envUrl);
  const page = inputs.page;
  // Never loopback or another product's baked default on a public host.
  if (page && isPublicHost(page.hostname)) return done(`${page.protocol}//api.${page.hostname}`, true);
  const localCompose = localComposeApiUrl(page);
  if (localCompose) return done(localCompose);
  return done(inputs.fallback);
}
