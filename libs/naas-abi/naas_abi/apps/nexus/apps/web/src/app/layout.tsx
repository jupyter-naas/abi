import { cache } from 'react';
import type { Metadata, Viewport } from 'next';
import localFont from 'next/font/local';
import Script from 'next/script';
import { AnalyticsPageTracker } from '@/components/analytics-page-tracker';
import { AuthSessionManager } from '@/components/auth-session-manager';
import { NotificationsLive } from '@/components/notifications/notifications-live';
import { ThemeProvider } from '@/components/theme-provider';
import { Toaster } from '@/components/ui/toast';
import { ViewBanner } from '@/components/view-as/view-banner';
import { TenantProvider } from '@/contexts/tenant-context';
import { WebSocketProvider } from '@/contexts/websocket-context';
import { parseDevAppUrls } from '@/lib/app-html';
import { VIEW_STORAGE_GUARD } from '@/lib/view-storage-guard';
import { BRAND_COLOR_BOOT } from '@/lib/brand-color-cache';
import { appleTouchIcon, viewportThemeColor } from '@/lib/web-app-manifest';
import './globals.css';

const inter = localFont({
  src: '../../public/fonts/Inter-Variable.woff2',
  variable: '--font-inter',
  display: 'swap',
  weight: '100 900',
});

const jetbrainsMono = localFont({
  src: '../../public/fonts/JetBrainsMono-Variable.woff2',
  variable: '--font-mono',
  display: 'swap',
  weight: '100 800',
});

const DEFAULT_TITLE = 'ABI Nexus | naas.ai';
const DEFAULT_DESCRIPTION =
  'The coordination platform where AI agents, knowledge, and humans connect into actionable intelligence.';
const DEFAULT_OG_IMAGE = '/abi-logo-rounded.png';
const DEFAULT_APP_NAME = 'Nexus';

const THEMES = new Set(['light', 'dark', 'system']);
// The theme of a browser that has none stored yet, when the platform sets none.
const DEFAULT_THEME = 'light';
// Past it, a page renders with the defaults (title, light) rather than wait.
const TENANT_FETCH_TIMEOUT_MS = 2000;

type TenantBranding = {
  title: string;
  /** The name the Home Screen shows: the site's name, else the tab title. */
  appName: string;
  description: string | null;
  ogImageUrl: string | null;
  faviconUrl: string | null;
  logoUrl: string | null;
  defaultTheme: string | null;
};

const FALLBACK_BRANDING: TenantBranding = {
  title: DEFAULT_TITLE,
  appName: DEFAULT_APP_NAME,
  description: null,
  ogImageUrl: null,
  faviconUrl: null,
  logoUrl: null,
  defaultTheme: null,
};

// One read per request for the metadata, the viewport and the layout: a fetch with an abort
// signal is not deduplicated by Next.
const fetchTenantBranding = cache(async (): Promise<TenantBranding> => {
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
    if (!res.ok) {
      return FALLBACK_BRANDING;
    }
    const data = await res.json();
    return {
      title: (data.og_title ?? data.tab_title ?? DEFAULT_TITLE) as string,
      appName: (data.name || data.tab_title || DEFAULT_APP_NAME) as string,
      description: (data.og_description ?? null) as string | null,
      ogImageUrl: (data.og_image_url ?? null) as string | null,
      faviconUrl: (data.favicon_url ?? null) as string | null,
      logoUrl: (data.logo_url ?? null) as string | null,
      // Platform Settings: the configuration's `tenant.default_theme`.
      defaultTheme: THEMES.has(data.default_theme) ? (data.default_theme as string) : null,
    };
  } catch {
    return FALLBACK_BRANDING;
  }
});

export async function generateMetadata(): Promise<Metadata> {
  const metadataBase = new URL(
    process.env.NEXT_PUBLIC_SITE_URL || 'http://localhost:3042'
  );

  const { title, appName, description, ogImageUrl, faviconUrl, logoUrl } = await fetchTenantBranding();
  const resolvedDescription = description ?? DEFAULT_DESCRIPTION;
  const ogImage = ogImageUrl || DEFAULT_OG_IMAGE;
  const iconUrl = faviconUrl || '/favicon.ico';

  return {
    metadataBase,
    title,
    description: resolvedDescription,
    openGraph: {
      title,
      description: resolvedDescription,
      images: [{ url: ogImage }],
    },
    twitter: {
      card: 'summary_large_image',
      title,
      description: resolvedDescription,
      images: [ogImage],
    },
    icons: {
      icon: iconUrl,
      shortcut: iconUrl,
      // The home screen icon of an iPhone: the tenant's logo, else ABI's at 180 px, never the favicon.
      apple: appleTouchIcon({ logo_url: logoUrl }),
    },
    // Added to the home screen, it opens full screen (`app/manifest.ts`), named after the tenant.
    appleWebApp: { capable: true, title: appName },
  };
}

// `cover`: the page runs under the notch and the home indicator, so the safe-area insets
// the phone shell pads with (`env(safe-area-inset-*)`) are no longer 0. The browser's bar
// takes the page's background in the app's theme: the platform's default theme here, then
// the theme the page shows (`ThemeColorSync`), not the phone's light or dark setting.
// `resizes-content`: Android's keyboard shrinks the page (by default it only covers it), so
// a bottom sheet and its field stay above the keyboard.
export async function generateViewport(): Promise<Viewport> {
  const { defaultTheme } = await fetchTenantBranding();
  return {
    width: 'device-width',
    initialScale: 1,
    viewportFit: 'cover',
    interactiveWidget: 'resizes-content',
    themeColor: viewportThemeColor(defaultTheme ?? DEFAULT_THEME),
  };
}

function getServerRuntimeConfig() {
  return {
    apiUrl:
      process.env.NEXUS_API_URL ||
      process.env.NEXT_PUBLIC_API_URL ||
      '',
    env:
      process.env.NEXUS_ENV ||
      process.env.NEXT_PUBLIC_NEXUS_ENV ||
      'local',
    websocketPath:
      process.env.NEXUS_WS_PATH ||
      process.env.NEXT_PUBLIC_WS_PATH ||
      '/ws/socket.io',
    frontendUrl:
      process.env.NEXUS_FRONTEND_URL ||
      process.env.NEXT_PUBLIC_FRONTEND_URL ||
      '',
    devAppUrls:
      (process.env.NEXUS_ENV || process.env.NEXT_PUBLIC_NEXUS_ENV || 'local') === 'local'
        ? parseDevAppUrls(process.env.NEXUS_DEV_APP_URLS)
        : {},
  };
}

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // Inline first so client modules never race an external /runtime-config.js
  // load (App Router can schedule async chunks before beforeInteractive src).
  const runtimeConfig = getServerRuntimeConfig();
  // A browser with no theme stored yet starts in the platform's (the sign-in landing
  // and the pages outside a workspace); a workspace then applies its organization's.
  // Same cached request as generateMetadata.
  const { defaultTheme } = await fetchTenantBranding();

  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`} suppressHydrationWarning>
      <head>
        {/* The workspace's or organization's colors this page last showed, before it paints: no
            flash of the platform's colors on a hard refresh (lib/brand-color-cache.ts). A plain
            inline script, run while the HTML is read: next/script's beforeInteractive waits for
            Next's runtime, after the first paint. */}
        <script id="nexus-brand-colors-boot" dangerouslySetInnerHTML={{ __html: BRAND_COLOR_BOOT }} />
      </head>
      <body className={`${inter.className} antialiased`}>
        {/* During a view ("View as") the browser keeps nothing: before any store exists. */}
        <Script
          id="nexus-view-storage-guard"
          strategy="beforeInteractive"
          dangerouslySetInnerHTML={{ __html: VIEW_STORAGE_GUARD }}
        />
        <Script
          id="nexus-runtime-config-inline"
          strategy="beforeInteractive"
          dangerouslySetInnerHTML={{
            __html: `window.__NEXUS_RUNTIME_CONFIG__=${JSON.stringify(runtimeConfig)};`,
          }}
        />
        <Script src="/runtime-config.js" strategy="beforeInteractive" />
        <ThemeProvider
          attribute="class"
          defaultTheme={defaultTheme ?? DEFAULT_THEME}
          enableSystem
          disableTransitionOnChange
        >
          <TenantProvider>
            <AuthSessionManager />
            <ViewBanner />
            <WebSocketProvider>
              <AnalyticsPageTracker />
              <NotificationsLive />
              {children}
            </WebSocketProvider>
            {/* The app's one toast stack: any component calls toast() from components/ui/toast. */}
            <Toaster />
          </TenantProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
