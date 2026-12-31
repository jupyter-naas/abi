const createNextIntlPlugin = require('next-intl/plugin');

// The language of a request and its catalog (#2138): no language in the URL, see src/i18n/README.md.
const withNextIntl = createNextIntlPlugin('./src/i18n/request.ts');

// A workspace page that was retired, and the one that replaced it. The IDE and the coding
// workspaces gave way to the agent sessions; code review moved into Code; Lab is retired;
// the Knowledge Graph explorer replaced Network (`class` opens the same class there).
const RETIRED_WORKSPACE_PAGES = [
  ['ide', 'agent-sessions'],
  ['code/workspaces', 'agent-sessions'],
  ['code/r/:owner/:repo/workspaces', 'code/r/:owner/:repo/sessions'],
  ['lab', 'code'],
  ['review', 'code/pulls'],
  ['graph/network', 'graph/explorer'],
];

// Next 16's dev server refuses the pages of any host but localhost, which then stay blank: name
// the Docker stack's domain (docker-compose.yml) and the host `abi dev up` is opened at.
const { NEXT_PUBLIC_SITE_URL: siteUrl = '', ABI_DEV_BROWSER_HOST: browserHost } = process.env;
const DEV_HOSTS = [URL.canParse(siteUrl) && new URL(siteUrl).hostname, browserHost].filter(Boolean);

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // Keep make check / production builds from overwriting a running dev server.
  // distDir must stay relative to this app (Next does not accept absolute paths).
  distDir: process.env.NODE_ENV === 'development' ? '.next-dev' : '.next',
  transpilePackages: ['@nexus/ui', '@embedpdf/snippet', 'three'],
  // next dev only: keep compiled pages for an hour (default 60s), so going back
  // from Organization/Platform Settings to a workspace does not recompile it.
  onDemandEntries: {
    maxInactiveAge: 60 * 60 * 1000,
    pagesBufferLength: 25,
  },
  allowedDevOrigins: DEV_HOSTS,
  // next dev would write an AGENTS.md of its own here, and again each time it is deleted:
  // this repository's are written by hand (apps/nexus/AGENTS.md).
  agentRules: false,
  experimental: {
    agentUpgrade: false,
    optimizePackageImports: ['lucide-react'],
    // Lightning CSS would turn `:dir(rtl)` into the page's language (`:lang(ar, he, …)`), and so turn
    // the arrows of a left-to-right part of an Arabic page (globals.css, #2241).
    lightningCssFeatures: { exclude: ['dir-selector'] },
  },
  // pnpm's strict package isolation stops the bundler from resolving this
  // ESM-only package through normal module lookup; point it directly to the
  // bundle file.
  turbopack: {
    resolveAlias: {
      '@embedpdf/snippet': './node_modules/@embedpdf/snippet/dist/embedpdf.js',
    },
  },
  async headers() {
    return [
      // The push service worker: always the latest copy, allowed to control the whole site.
      {
        source: '/sw.js',
        headers: [
          { key: 'Cache-Control', value: 'no-cache, no-store, must-revalidate' },
          { key: 'Service-Worker-Allowed', value: '/' },
          { key: 'Content-Type', value: 'application/javascript; charset=utf-8' },
        ],
      },
    ];
  },
  async redirects() {
    return [
      // Workspace Settings → Theme was renamed Settings → General.
      {
        source: '/workspace/:workspaceId/settings/theme',
        destination: '/workspace/:workspaceId/settings/general',
        permanent: true,
      },
      // Retired pages, kept for bookmarks (the query string is carried over), at both
      // workspace prefixes: src/proxy.ts rewrites `/org/:orgSlug/workspace/...` after
      // redirects run, so that prefix needs its own.
      ...RETIRED_WORKSPACE_PAGES.flatMap(([from, to]) =>
        ['/workspace/:workspaceId', '/org/:orgSlug/workspace/:workspaceId'].map((prefix) => ({
          source: `${prefix}/${from}`,
          destination: `${prefix}/${to}`,
          permanent: true,
        })),
      ),
      // Account › Security had nothing to act on: removed (Profile says who deletes an account).
      {
        source: '/account/security',
        destination: '/account/profile',
        permanent: true,
      },
    ];
  },
  async rewrites() {
    return [
      {
        source: '/login',
        destination: '/auth/login',
      },
      {
        source: '/register',
        destination: '/auth/register',
      },
      // /app-html/* is handled by the route handler (or Caddy → ABI). Do not
      // rewrite here and never add a credential for anonymous browsers: only
      // the caller's own (a session's app link, an ``abi_gk_`` link) opens it.
    ];
  },
  images: {
    // Image Optimization API (/_next/image) is on: Next >= 15.5.24 fixes the AVIF
    // RCE (GHSA-2xp9-vwfh-vxw4). Only remotePatterns hosts are optimized; data: URLs
    // and arbitrary web-search thumbnails keep `unoptimized` on their <Image>.
    remotePatterns: [
      {
        protocol: 'https',
        hostname: 'upload.wikimedia.org',
      },
      {
        protocol: 'https',
        hostname: 'duckduckgo.com',
      },
      {
        protocol: 'https',
        hostname: '*.wikipedia.org',
      },
    ],
  },
};

module.exports = withNextIntl(nextConfig);
