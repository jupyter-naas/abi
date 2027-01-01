import { createRequire } from 'node:module';
import { afterEach, describe, expect, it, vi } from 'vitest';

const require = createRequire(import.meta.url);

const atLeast = (version: string, min: [number, number, number]) => {
  const parts = version.split('.').map((n) => parseInt(n, 10));
  for (let i = 0; i < 3; i += 1) {
    if ((parts[i] ?? 0) !== min[i]) return (parts[i] ?? 0) > min[i];
  }
  return true;
};

describe('next.config.js security settings', () => {
  it('runs a Next.js release with the AVIF image-optimizer RCE fixed', () => {
    // GHSA-2xp9-vwfh-vxw4: unauthenticated RCE in /_next/image, fixed in 15.5.24.
    const nextVersion: string = require('next/package.json').version;
    expect(atLeast(nextVersion, [15, 5, 24])).toBe(true);
  });

  it('enables the Image Optimization API only for allow-listed remote hosts', () => {
    const config = require('../next.config.js');
    expect(config.images?.unoptimized).not.toBe(true);
    for (const pattern of config.images?.remotePatterns ?? []) {
      expect(pattern.protocol).toBe('https');
      expect(pattern.hostname).not.toBe('**');
    }
  });
});

describe('next.config.js retired workspace routes', () => {
  it('sends each retired page to the one that replaced it, query kept by Next', async () => {
    const config = require('../next.config.js');
    const redirects: { source: string; destination: string }[] = await config.redirects();
    const to = Object.fromEntries(redirects.map((r) => [r.source, r.destination]));
    expect(to['/workspace/:workspaceId/ide']).toBe('/workspace/:workspaceId/agent-sessions');
    expect(to['/workspace/:workspaceId/code/workspaces']).toBe('/workspace/:workspaceId/agent-sessions');
    expect(to['/workspace/:workspaceId/code/r/:owner/:repo/workspaces']).toBe(
      '/workspace/:workspaceId/code/r/:owner/:repo/sessions',
    );
    expect(to['/workspace/:workspaceId/lab']).toBe('/workspace/:workspaceId/code');
    expect(to['/workspace/:workspaceId/review']).toBe('/workspace/:workspaceId/code/pulls');
    expect(to['/workspace/:workspaceId/graph/network']).toBe('/workspace/:workspaceId/graph/explorer');
    expect(to['/org/:orgSlug/workspace/:workspaceId/ide']).toBe('/org/:orgSlug/workspace/:workspaceId/agent-sessions');
    expect(to['/org/:orgSlug/workspace/:workspaceId/code/workspaces']).toBe(
      '/org/:orgSlug/workspace/:workspaceId/agent-sessions',
    );
    expect(to['/org/:orgSlug/workspace/:workspaceId/lab']).toBe('/org/:orgSlug/workspace/:workspaceId/code');
    expect(to['/org/:orgSlug/workspace/:workspaceId/review']).toBe('/org/:orgSlug/workspace/:workspaceId/code/pulls');
    expect(to['/org/:orgSlug/workspace/:workspaceId/graph/network']).toBe(
      '/org/:orgSlug/workspace/:workspaceId/graph/explorer',
    );
    expect(to['/account/notifications']).toBeUndefined();
    expect(to['/account/security']).toBe('/account/profile');
  });
});

describe('next.config.js hosts the dev server answers (#2212)', () => {
  afterEach(() => vi.unstubAllEnvs());

  // The hosts are read when the file loads: a fresh copy each time.
  const allowed = (siteUrl: string, browserHost: string): string[] => {
    vi.stubEnv('NEXT_PUBLIC_SITE_URL', siteUrl);
    vi.stubEnv('ABI_DEV_BROWSER_HOST', browserHost);
    delete require.cache[require.resolve('../next.config.js')];
    return require('../next.config.js').allowedDevOrigins;
  };

  it('allows the domain of the Docker stack and the host `abi dev up` is opened at', () => {
    expect(allowed('https://nexus.example.com', '172.20.0.5')).toEqual(['nexus.example.com', '172.20.0.5']);
  });

  it('allows nothing more when neither is set, or the domain is empty', () => {
    expect(allowed('', '')).toEqual([]);
    expect(allowed('https://', '')).toEqual([]);
  });
});

describe('next.config.js CSS (#2212)', () => {
  it('leaves `:dir(rtl)` as written: a left-to-right part of an Arabic page keeps its arrows', () => {
    expect(require('../next.config.js').experimental.lightningCssFeatures.exclude).toContain('dir-selector');
  });
});
