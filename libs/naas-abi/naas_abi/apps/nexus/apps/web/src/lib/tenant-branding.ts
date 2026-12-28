import { cache } from 'react';
import { type FailureBackoff, fetchPublicJson } from '@/lib/internal-api';

const DEFAULT_APP_NAME = 'Nexus';
const THEMES = new Set(['light', 'dark', 'system']);
// Past it, a page renders with the defaults (title, light) rather than wait.
const TENANT_FETCH_TIMEOUT_MS = 2000;

/** What the root layout reads of `/api/tenant`, on the server. */
export type TenantBranding = {
  /** The configuration's tab or Open Graph title; null: the catalog's. */
  title: string | null;
  /** The name the Home Screen shows: the platform's, else the tab title. */
  appName: string;
  description: string | null;
  ogImageUrl: string | null;
  faviconUrl: string | null;
  logoUrl: string | null;
  defaultTheme: string | null;
};

export const FALLBACK_BRANDING: TenantBranding = {
  title: null,
  appName: DEFAULT_APP_NAME,
  description: null,
  ogImageUrl: null,
  faviconUrl: null,
  logoUrl: null,
  defaultTheme: null,
};

export function parseTenantBranding(data: Record<string, unknown>): TenantBranding {
  const text = (value: unknown) => (typeof value === 'string' && value ? value : null);
  return {
    title: text(data.og_title) ?? text(data.tab_title),
    appName: text(data.name) ?? text(data.tab_title) ?? DEFAULT_APP_NAME,
    description: text(data.og_description),
    ogImageUrl: text(data.og_image_url),
    faviconUrl: text(data.favicon_url),
    logoUrl: text(data.logo_url),
    // Platform Settings: the configuration's `tenant.default_theme`.
    defaultTheme: typeof data.default_theme === 'string' && THEMES.has(data.default_theme) ? data.default_theme : null,
  };
}

/**
 * One read per request for the metadata, the viewport and the layout: a fetch with an abort signal
 * is not deduplicated by Next.
 */
// When `/api/tenant` failed, the defaults are kept this long before asking again, so an API that is
// down does not cost every page the whole timeout.
const backoff: FailureBackoff = { ms: 10_000, failedAt: 0 };

export const fetchTenantBranding = cache(async (): Promise<TenantBranding> => {
  // The root layout waits on it: an API that hangs must not hold every page.
  const data = await fetchPublicJson<Record<string, unknown>>('/api/tenant', {
    revalidate: 60,
    timeoutMs: TENANT_FETCH_TIMEOUT_MS,
    backoff,
  });
  return data ? parseTenantBranding(data) : FALLBACK_BRANDING;
});
