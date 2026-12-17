const path = require('path');

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // No `X-Powered-By: Next.js` (#904, Gn6).
  poweredByHeader: false,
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
  experimental: {
    optimizePackageImports: ['lucide-react'],
  },
  // pnpm's strict package isolation stops the bundler from resolving this
  // ESM-only package through normal module lookup; point it directly to the
  // bundle file. Next 16 builds with Turbopack, Next 15 with webpack: both
  // carry the alias.
  turbopack: {
    resolveAlias: {
      '@embedpdf/snippet': './node_modules/@embedpdf/snippet/dist/embedpdf.js',
    },
  },
  webpack(config) {
    config.resolve.alias['@embedpdf/snippet'] = path.resolve(
      __dirname,
      'node_modules/@embedpdf/snippet/dist/embedpdf.js'
    );
    return config;
  },
  // Headers of every response (#904, G4). Pages also get a nonce Content-Security-Policy
  // (frame-ancestors 'none') and, over https, HSTS from the middleware
  // (src/lib/security-headers.ts). SAMEORIGIN, not DENY: the bundled module apps under
  // /app-html/ are framed by Nexus itself.
  async headers() {
    return [
      {
        source: '/(.*)',
        headers: [
          { key: 'X-Content-Type-Options', value: 'nosniff' },
          { key: 'Referrer-Policy', value: 'strict-origin-when-cross-origin' },
          { key: 'X-Frame-Options', value: 'SAMEORIGIN' },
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
      // /app-html/* is handled by its route handler, which sends an app link to
      // the app's grant URL on the API origin (a module's app never runs on this
      // one). Do not rewrite here and never add a credential for anonymous browsers.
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

module.exports = nextConfig;
