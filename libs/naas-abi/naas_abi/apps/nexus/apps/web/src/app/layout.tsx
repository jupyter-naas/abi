import type { Metadata } from 'next';
import { headers } from 'next/headers';
import localFont from 'next/font/local';
import { AnalyticsPageTracker } from '@/components/analytics-page-tracker';
import { AuthSessionManager } from '@/components/auth-session-manager';
import { ReceivedInvitations } from '@/components/invitations/received-invitations';
import { ThemeProvider } from '@/components/theme-provider';
import { Toaster } from '@/components/ui/toast';
import { ViewBanner } from '@/components/view-as/view-banner';
import { TenantProvider } from '@/contexts/tenant-context';
import { WebSocketProvider } from '@/contexts/websocket-context';
import { serverRuntimeConfig } from '@/lib/server-runtime-config';
import { parseDevAppUrls } from '@/lib/app-html';
import { VIEW_STORAGE_GUARD } from '@/lib/view-storage-guard';
import { BRAND_COLOR_BOOT } from '@/lib/brand-color-cache';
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

const THEMES = new Set(['light', 'dark', 'system']);
// The theme of a browser that has none stored yet, when the platform sets none.
const DEFAULT_THEME = 'dark';
// Past it, a page renders with the defaults (title, dark) rather than wait.
const TENANT_FETCH_TIMEOUT_MS = 2000;

async function fetchTenantBranding(): Promise<{
  title: string;
  description: string | null;
  ogImageUrl: string | null;
  faviconUrl: string | null;
  defaultTheme: string | null;
}> {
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
      return { title: DEFAULT_TITLE, description: null, ogImageUrl: null, faviconUrl: null, defaultTheme: null };
    }
    const data = await res.json();
    return {
      title: (data.og_title ?? data.tab_title ?? DEFAULT_TITLE) as string,
      description: (data.og_description ?? null) as string | null,
      ogImageUrl: (data.og_image_url ?? null) as string | null,
      faviconUrl: (data.favicon_url ?? null) as string | null,
      // Platform Settings: the configuration's `tenant.default_theme`.
      defaultTheme: THEMES.has(data.default_theme) ? (data.default_theme as string) : null,
    };
  } catch {
    return { title: DEFAULT_TITLE, description: null, ogImageUrl: null, faviconUrl: null, defaultTheme: null };
  }
}

export async function generateMetadata(): Promise<Metadata> {
  const metadataBase = new URL(
    process.env.NEXT_PUBLIC_SITE_URL || 'http://localhost:3042'
  );

  const { title, description, ogImageUrl, faviconUrl } = await fetchTenantBranding();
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
      apple: iconUrl,
    },
  };
}

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // The page's CSP nonce (middleware.ts, lib/security-headers.ts): our inline scripts
  // and next-themes' carry it; Next puts it on its own. Reading it renders every page
  // per request, as a nonce must be new on each.
  const nonce = (await headers()).get('x-nonce') ?? undefined;
  // Inline, so the config is there before /runtime-config.js and any module.
  const serverConfig = serverRuntimeConfig();
  const runtimeConfig = {
    ...serverConfig,
    // Catalog id → dev URL (`NEXUS_DEV_APP_URLS`), with `NEXUS_ENV` local only.
    devAppUrls:
      serverConfig.env === 'local' ? parseDevAppUrls(process.env.NEXUS_DEV_APP_URLS) : {},
  };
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
            Next's runtime, after the first paint. It carries the page's nonce, as the
            scripts below (the CSP blocks an inline script without it). */}
        <script
          id="nexus-brand-colors-boot"
          nonce={nonce}
          suppressHydrationWarning
          dangerouslySetInnerHTML={{ __html: BRAND_COLOR_BOOT }}
        />
      </head>
      <body className={`${inter.className} antialiased`}>
        {/* Plain scripts, parsed before the app's modules run (they run only once the page
            hydrates, from data streamed after these): during a view ("View as") the
            browser keeps nothing, before any store exists; then the runtime config. Each
            carries the page's nonce; the browser hides it from the DOM once the script
            ran, hence suppressHydrationWarning. */}
        <script
          id="nexus-view-storage-guard"
          nonce={nonce}
          suppressHydrationWarning
          dangerouslySetInnerHTML={{ __html: VIEW_STORAGE_GUARD }}
        />
        <script
          id="nexus-runtime-config-inline"
          nonce={nonce}
          suppressHydrationWarning
          dangerouslySetInnerHTML={{
            __html: `window.__NEXUS_RUNTIME_CONFIG__=${JSON.stringify(runtimeConfig).replace(/</g, '\\u003c')};`,
          }}
        />
        {/* Synchronous on purpose: the container's config (docker-entrypoint.sh) is in place before any module reads it. */}
        {/* eslint-disable-next-line @next/next/no-sync-scripts */}
        <script src="/runtime-config.js" nonce={nonce} suppressHydrationWarning />
        <ThemeProvider
          attribute="class"
          defaultTheme={defaultTheme ?? DEFAULT_THEME}
          enableSystem
          disableTransitionOnChange
          nonce={nonce}
        >
          <TenantProvider>
            <AuthSessionManager />
            <ViewBanner />
            <ReceivedInvitations />
            <WebSocketProvider>
              <AnalyticsPageTracker />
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
