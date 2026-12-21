import { cache } from 'react';
import { isLocale, type Locale } from '@/i18n/config';

const THEMES = new Set(['light', 'dark', 'system']);
// Past it, a page renders with the defaults (title, light, the browser's language) rather than wait.
const TENANT_FETCH_TIMEOUT_MS = 2000;

/** What the root layout and the language resolution read of `/api/tenant`, on the server. */
export type TenantBranding = {
  /** The configuration's tab or Open Graph title; null: the catalog's. */
  title: string | null;
  description: string | null;
  ogImageUrl: string | null;
  faviconUrl: string | null;
  logoUrl: string | null;
  defaultTheme: string | null;
  /** The configuration's `tenant.default_language` (D4), when it is a language Nexus has. */
  defaultLanguage: Locale | null;
};

export const FALLBACK_BRANDING: TenantBranding = {
  title: null,
  description: null,
  ogImageUrl: null,
  faviconUrl: null,
  logoUrl: null,
  defaultTheme: null,
  defaultLanguage: null,
};

export function parseTenantBranding(data: Record<string, unknown>): TenantBranding {
  const text = (value: unknown) => (typeof value === 'string' && value ? value : null);
  return {
    title: text(data.og_title) ?? text(data.tab_title),
    description: text(data.og_description),
    ogImageUrl: text(data.og_image_url),
    faviconUrl: text(data.favicon_url),
    logoUrl: text(data.logo_url),
    // Platform Settings: the configuration's `tenant.default_theme`.
    defaultTheme: typeof data.default_theme === 'string' && THEMES.has(data.default_theme) ? data.default_theme : null,
    defaultLanguage: isLocale(data.default_language) ? data.default_language : null,
  };
}

/**
 * One read per request for the metadata, the viewport, the layout and the request's language: a
 * fetch with an abort signal is not deduplicated by Next.
 */
// When `/api/tenant` failed, the defaults are kept this long before asking again, so an API that is
// down does not cost every page the whole timeout.
const FAILURE_BACKOFF_MS = 10_000;
let failedAt = 0;

export const fetchTenantBranding = cache(async (): Promise<TenantBranding> => {
  if (Date.now() - failedAt < FAILURE_BACKOFF_MS) return FALLBACK_BRANDING;
  const apiBase =
    process.env.NEXUS_INTERNAL_API_URL ||
    process.env.NEXUS_API_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    'http://localhost:9879';

  try {
    // The root layout waits on it: an API that hangs must not hold every page.
    const res = await fetch(`${apiBase}/api/tenant`, {
      next: { revalidate: 60 },
      signal: AbortSignal.timeout(TENANT_FETCH_TIMEOUT_MS),
    });
    if (!res.ok) throw new Error(`tenant ${res.status}`);
    return parseTenantBranding((await res.json()) as Record<string, unknown>);
  } catch {
    failedAt = Date.now();
    return FALLBACK_BRANDING;
  }
});
