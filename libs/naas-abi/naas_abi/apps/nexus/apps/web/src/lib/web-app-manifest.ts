import type { MetadataRoute } from 'next';

/** The app's background in the light theme (`--background-hex` in globals.css), the default theme. */
export const LIGHT_BACKGROUND = '#FCFCFC';
/** The same in the dark theme. */
export const DARK_BACKGROUND = '#19191C';

const FALLBACK_NAME = 'Nexus';

/** What the manifest reads of `GET /api/tenant`. */
export type TenantManifestBranding = {
  name?: string | null;
  tab_title?: string | null;
  background_color?: string | null;
};

/** The installed app's manifest: the tenant's name and background when it has them, else Nexus. */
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
    icons: [
      { src: '/favicon.ico', sizes: '35x35', type: 'image/png' },
      { src: '/abi-logo-rounded.png', sizes: '1024x1024', type: 'image/png', purpose: 'any' },
    ],
  };
}
