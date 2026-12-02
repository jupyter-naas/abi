const path = require('path');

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
  experimental: {
    optimizePackageImports: ['lucide-react'],
  },
  webpack(config) {
    // pnpm's strict package isolation stops webpack from resolving this ESM-only
    // package through normal module lookup; point it directly to the bundle file.
    config.resolve.alias['@embedpdf/snippet'] = path.resolve(
      __dirname,
      'node_modules/@embedpdf/snippet/dist/embedpdf.js'
    );
    return config;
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
      // rewrite here and never forge ABI_API_KEY for anonymous browsers.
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
