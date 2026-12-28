import type { MetadataRoute, Viewport } from 'next';

/** The app's background in the light theme (`--background-hex` in globals.css), the default theme. */
export const LIGHT_BACKGROUND = '#FCFCFC';
/** The same in the dark theme. */
export const DARK_BACKGROUND = '#19191C';

const FALLBACK_NAME = 'Nexus';

/** ABI's logo at 180 px, the size of an iPhone's home screen icon (public/). */
const APPLE_ICON = { url: '/apple-touch-icon.png', sizes: '180x180' };

/** What the manifest reads of `GET /api/tenant`. */
export type TenantManifestBranding = {
  name?: string | null;
  tab_title?: string | null;
  background_color?: string | null;
  /** The tenant's square logo (Platform Settings › Branding), at its own size. */
  logo_url?: string | null;
};

function tenantLogo(tenant: TenantManifestBranding | null): string | null {
  return tenant?.logo_url?.trim() || null;
}

/** The installed app's icons: the tenant's logo when it has one, else ABI's. */
function manifestIcons(tenant: TenantManifestBranding | null): MetadataRoute.Manifest['icons'] {
  const logo = tenantLogo(tenant);
  if (logo) return [{ src: logo, sizes: 'any', purpose: 'any' }];
  return [
    { src: '/favicon.ico', sizes: '35x35', type: 'image/png' },
    { src: APPLE_ICON.url, sizes: APPLE_ICON.sizes, type: 'image/png' },
    { src: '/abi-logo-rounded.png', sizes: '1024x1024', type: 'image/png', purpose: 'any' },
  ];
}

/**
 * The iPhone's home screen icon: the tenant's logo, else ABI's at 180 px. Never the
 * favicon, often a few pixels wide and blurred once scaled up.
 */
export function appleTouchIcon(tenant: TenantManifestBranding | null): { url: string; sizes?: string } {
  const logo = tenantLogo(tenant);
  return logo ? { url: logo } : APPLE_ICON;
}

/**
 * The browser bar's colour: the app's background in the theme it shows (light, dark, or
 * the system's when set to follow it), not the phone's own setting.
 */
export function themeColorFor(resolvedTheme: string | undefined): string {
  return resolvedTheme === 'dark' ? DARK_BACKGROUND : LIGHT_BACKGROUND;
}

/**
 * The server's `theme-color`, before the page knows its theme: the platform's default
 * theme, or the phone's setting when the platform follows the system.
 */
export function viewportThemeColor(defaultTheme: string): Viewport['themeColor'] {
  if (defaultTheme !== 'system') return themeColorFor(defaultTheme);
  return [
    { media: '(prefers-color-scheme: light)', color: LIGHT_BACKGROUND },
    { media: '(prefers-color-scheme: dark)', color: DARK_BACKGROUND },
  ];
}

/** The installed app's manifest: the tenant's name, background and logo when it has them, else Nexus. */
export function buildManifest(tenant: TenantManifestBranding | null): MetadataRoute.Manifest {
  const name = tenant?.name?.trim() || tenant?.tab_title?.trim() || FALLBACK_NAME;
  const color = tenant?.background_color || LIGHT_BACKGROUND;
  return {
    name,
    short_name: name,
    start_url: '/',
    display: 'standalone',
    background_color: color,
    theme_color: color,
    icons: manifestIcons(tenant),
  };
}
