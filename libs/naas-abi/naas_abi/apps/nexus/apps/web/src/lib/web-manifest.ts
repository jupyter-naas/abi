/**
 * The web app manifest (`/manifest.webmanifest`): what a phone or a desktop browser
 * needs to install Nexus, named and colored after the tenant (`/api/tenant`). The
 * default icons in `public/icons/app/` are always listed; the tenant's logo comes
 * first when it is an SVG (a raster logo has no size a manifest can state: browsers
 * refuse `sizes: any` for it).
 */

export type TenantForManifest = {
  name?: string | null;
  tab_title?: string | null;
  logo_url?: string | null;
  primary_color?: string | null;
  background_color?: string | null;
};

export type ManifestIcon = { src: string; sizes: string; type?: string; purpose?: 'any' | 'maskable' };

export type WebManifest = {
  name: string;
  short_name: string;
  start_url: string;
  scope: string;
  display: 'standalone';
  background_color: string;
  theme_color: string;
  icons: ManifestIcon[];
};

export const DEFAULT_APP_NAME = 'Nexus';
const DEFAULT_BACKGROUND = '#FFFFFF';
const DEFAULT_THEME = '#34D399';
// A Home Screen label is cut past about 12 characters.
const SHORT_NAME_MAX = 12;

export const DEFAULT_ICONS: readonly ManifestIcon[] = [
  { src: '/icons/app/icon-192.png', sizes: '192x192', type: 'image/png', purpose: 'any' },
  { src: '/icons/app/icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'any' },
  { src: '/icons/app/maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
];

const HEX_COLOR = /^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i;

function color(value: string | null | undefined, fallback: string): string {
  const trimmed = value?.trim();
  return trimmed && HEX_COLOR.test(trimmed) ? trimmed : fallback;
}

/** A vector logo the browser can fetch: an http(s) URL or a path of this site, to an SVG. */
function logoIcon(url: string | null | undefined): ManifestIcon | null {
  const value = url?.trim();
  if (!value) return null;
  const fetchable = /^https?:\/\//i.test(value) || (value.startsWith('/') && !value.startsWith('//'));
  const svg = /\.svg$/i.test(value.split(/[?#]/)[0]);
  return fetchable && svg ? { src: value, sizes: 'any', type: 'image/svg+xml', purpose: 'any' } : null;
}

export function buildManifest(tenant: TenantForManifest | null): WebManifest {
  const name = tenant?.name?.trim() || tenant?.tab_title?.trim() || DEFAULT_APP_NAME;
  const shortName = name.length > SHORT_NAME_MAX ? name.split(/[\s|·–—-]+/)[0] || name.slice(0, SHORT_NAME_MAX) : name;
  const logo = logoIcon(tenant?.logo_url);
  return {
    name,
    short_name: shortName.slice(0, SHORT_NAME_MAX),
    start_url: '/',
    scope: '/',
    display: 'standalone',
    background_color: color(tenant?.background_color, DEFAULT_BACKGROUND),
    theme_color: color(tenant?.primary_color, DEFAULT_THEME),
    icons: logo ? [logo, ...DEFAULT_ICONS] : [...DEFAULT_ICONS],
  };
}
