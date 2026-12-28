import type { Metadata, Viewport } from 'next';
import { getLocale, getMessages, getTranslations } from 'next-intl/server';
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
import { fetchTenantBranding } from '@/lib/tenant-branding';
import { IntlRootProvider } from '@/i18n/client-provider';
import { localeDirection } from '@/i18n/direction';
import { LocaleSync } from '@/i18n/locale-sync';
import { requestLanguages } from '@/i18n/request';
import { pickMessages, ROOT_NAMESPACES, type CatalogMessages } from '@/i18n/messages';
import './globals.css';

const inter = localFont({
  src: '../../public/fonts/Inter-Variable.woff2',
  variable: '--font-inter',
  display: 'swap',
  weight: '100 900',
  // The file holds Latin alone: Cyrillic, Han, kana, Hangul and Devanagari take the system's
  // sans-serif (picked by `<html lang>`), never the browser's serif.
  fallback: ['system-ui', 'sans-serif'],
});

// Arabic letters (#2241, D6): IBM Plex Sans Arabic (OFL, public/fonts/IBMPlexSansArabic-OFL.txt),
// the Arabic glyphs alone. First in the stack (tailwind.config.ts, `fontFamily.sans`) but limited to
// the Arabic blocks by its unicode-range, so Latin letters stay in Inter and the browser fetches it
// only for a page that shows Arabic: never preloaded, and no fallback face of its own, which would
// otherwise take the Latin letters from Inter.
const plexArabic = localFont({
  src: [
    { path: '../../public/fonts/IBMPlexSansArabic-Regular.woff2', weight: '400' },
    { path: '../../public/fonts/IBMPlexSansArabic-Medium.woff2', weight: '500' },
    { path: '../../public/fonts/IBMPlexSansArabic-SemiBold.woff2', weight: '600' },
    { path: '../../public/fonts/IBMPlexSansArabic-Bold.woff2', weight: '700' },
  ],
  variable: '--font-arabic',
  display: 'swap',
  preload: false,
  adjustFontFallback: false,
  declarations: [{ prop: 'unicode-range', value: 'U+0600-06FF, U+0750-077F, U+0870-08FF, U+FB50-FDFF, U+FE70-FEFC' }],
});

const jetbrainsMono = localFont({
  src: '../../public/fonts/JetBrainsMono-Variable.woff2',
  variable: '--font-mono',
  display: 'swap',
  weight: '100 800',
  fallback: ['ui-monospace', 'monospace'],
});

const DEFAULT_OG_IMAGE = '/abi-logo-rounded.png';

// The theme of a browser that has none stored yet, when the platform sets none.
const DEFAULT_THEME = 'light';

export async function generateMetadata(): Promise<Metadata> {
  const metadataBase = new URL(
    process.env.NEXT_PUBLIC_SITE_URL || 'http://localhost:3042'
  );

  const [branding, t] = await Promise.all([fetchTenantBranding(), getTranslations('shell.metadata')]);
  const { appName, ogImageUrl, faviconUrl, logoUrl } = branding;
  // The configuration's title and description, else the catalog's, in the page's language.
  const title = branding.title ?? t('title');
  const resolvedDescription = branding.description ?? t('description');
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
  const [{ defaultTheme }, locale, messages, languages] = await Promise.all([
    fetchTenantBranding(),
    getLocale(),
    getMessages(),
    requestLanguages(),
  ]);

  return (
    // The page's direction comes from its language (#2241, D1), on the server: no flash.
    <html
      lang={locale}
      dir={localeDirection(locale)}
      // globals.css scrolls smoothly; without this, Next 16 would animate the jump to the top of
      // each new page too.
      data-scroll-behavior="smooth"
      className={`${inter.variable} ${plexArabic.variable} ${jetbrainsMono.variable}`}
      suppressHydrationWarning
    >
      <head>
        {/* The workspace's or organization's colors this page last showed, before it paints: no
            flash of the platform's colors on a hard refresh (lib/brand-color-cache.ts). A plain
            inline script, run while the HTML is read: next/script's beforeInteractive waits for
            Next's runtime, after the first paint. */}
        <script id="nexus-brand-colors-boot" dangerouslySetInnerHTML={{ __html: BRAND_COLOR_BOOT }} />
      </head>
      <body className="font-sans antialiased">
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
          {/* The page's language (D4, #2186) and the namespaces every page needs; a feature adds its own
              (IntlScope, src/i18n/README.md). */}
          <IntlRootProvider
            locale={locale}
            messages={pickMessages(messages as CatalogMessages, ROOT_NAMESPACES)}
            languages={languages.map(({ code, name }) => ({ code, name }))}
          >
            <TenantProvider>
              <LocaleSync />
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
          </IntlRootProvider>
        </ThemeProvider>
      </body>
    </html>
  );
}
