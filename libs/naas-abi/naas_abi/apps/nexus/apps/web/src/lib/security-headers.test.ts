import { createRequire } from 'node:module';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { NextRequest } from 'next/server';

import { middleware } from '@/middleware';
import {
  apiOriginFor,
  contentSecurityPolicy,
  isPagePath,
  newNonce,
  strictTransportSecurity,
} from './security-headers';

const require = createRequire(import.meta.url);

/** `directive -> sources` of a policy. */
function directives(policy: string): Record<string, string[]> {
  const out: Record<string, string[]> = {};
  for (const part of policy.split(';')) {
    const [name, ...sources] = part.trim().split(/\s+/);
    if (name) out[name] = sources;
  }
  return out;
}

const BASE = {
  nonce: 'abc123',
  apiOrigin: 'https://api.nexus.example.com',
  development: false,
};

describe('contentSecurityPolicy (#904, G4)', () => {
  const csp = directives(contentSecurityPolicy(BASE));

  it('runs only this origin and scripts carrying the nonce', () => {
    expect(csp['default-src']).toEqual(["'self'"]);
    expect(csp['script-src']).toContain("'self'");
    expect(csp['script-src']).toContain("'nonce-abc123'");
    expect(csp['script-src']).not.toContain("'unsafe-inline'");
    expect(csp['script-src']).not.toContain("'unsafe-eval'");
    expect(csp['script-src']).not.toContain('https:');
    // Every other script host is one package's path, never a whole CDN.
    for (const source of csp['script-src'].filter(s => s.startsWith('https://'))) {
      expect(source).toMatch(/^https:\/\/cdn\.jsdelivr\.net\/npm\/[^/]+@[0-9.]+\/$/);
    }
    expect(csp['object-src']).toEqual(["'none'"]);
    expect(csp['base-uri']).toEqual(["'self'"]);
    expect(csp['form-action']).toEqual(["'self'"]);
  });

  it('is never framed', () => {
    expect(csp['frame-ancestors']).toEqual(["'none'"]);
  });

  it('connects to this origin and the API, its WebSocket included', () => {
    expect(csp['connect-src']).toContain("'self'");
    expect(csp['connect-src']).toContain('https://api.nexus.example.com');
    expect(csp['connect-src']).toContain('wss://api.nexus.example.com');
    expect(csp['connect-src']).not.toContain('https:');
    expect(csp['connect-src']).not.toContain('*');
  });

  it('loads styles and fonts over https: a style runs no script', () => {
    // The srcdoc frames that remain (cover thumbnails, email bodies) inherit this
    // policy and render CDN stylesheets and icon fonts.
    expect(csp['style-src']).toEqual(["'self'", "'unsafe-inline'", 'https:']);
    expect(csp['font-src']).toEqual(["'self'", 'data:', 'https:']);
  });

  it('frames this origin, the API and https apps; images from https, data and blob', () => {
    expect(csp['frame-src']).toEqual(expect.arrayContaining(["'self'", 'https://api.nexus.example.com', 'blob:']));
    expect(csp['img-src']).toEqual(expect.arrayContaining(["'self'", 'data:', 'blob:', 'https://api.nexus.example.com']));
    expect(csp['img-src']).not.toContain('http:');
    expect(csp['worker-src']).toEqual(["'self'", 'blob:']);
  });

  it('upgrades insecure requests on an https page only', () => {
    expect(csp['upgrade-insecure-requests']).toBeDefined();
    const http = directives(contentSecurityPolicy({ ...BASE, apiOrigin: 'http://localhost:9879', https: false }));
    expect(http['upgrade-insecure-requests']).toBeUndefined();
    expect(http['connect-src']).toContain('ws://localhost:9879');
  });

  it('allows eval in development only (React Refresh)', () => {
    const dev = directives(contentSecurityPolicy({ ...BASE, development: true }));
    expect(dev['script-src']).toContain("'unsafe-eval'");
  });
});

describe('apiOriginFor', () => {
  it('reads the configured API URL', () => {
    expect(apiOriginFor('https://nexus.example.com', { runtimeUrl: 'https://api.example.com/base/' })).toBe(
      'https://api.example.com',
    );
  });

  it('derives the API host the browser does when none is configured', () => {
    expect(apiOriginFor('https://nexus.example.com', {})).toBe('https://api.nexus.example.com');
    expect(apiOriginFor('https://nexus.localhost', {})).toBe('https://api.localhost');
    expect(apiOriginFor('http://localhost:3000', {})).toBe('http://localhost:9879');
  });
});

/**
 * The page's policy allows the API the page calls: for each deployment shape, the
 * origin the middleware puts in connect-src is the one `getApiUrl()` returns in the
 * browser, given the runtime config the layout writes and the bundle's env.
 */
describe('the policy and the browser agree on the API (#904, G4, review round 1)', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  type Case = { page: string; nexusApiUrl?: string; publicApiUrl?: string; nexusEnv?: string; forwarded?: boolean };
  const CASES: Case[] = [
    // .env.example: the local API behind Caddy's https://nexus.localhost: the page calls api.localhost.
    { page: 'https://nexus.localhost', nexusApiUrl: 'http://127.0.0.1:9879' },
    { page: 'https://nexus.localhost', nexusApiUrl: 'http://localhost:9879', publicApiUrl: 'http://localhost:9879' },
    // https://localhost through Caddy with a loopback API: the API stays the http one.
    { page: 'https://localhost', nexusApiUrl: 'http://127.0.0.1:9879', forwarded: true },
    { page: 'http://localhost:3000', nexusApiUrl: 'http://127.0.0.1:9879' },
    { page: 'http://localhost:3000' },
    { page: 'https://nexus.localhost' },
    { page: 'https://nexus.example.com' },
    { page: 'https://nexus.example.com', nexusApiUrl: 'https://api.example.com' },
    { page: 'https://nexus.example.com', publicApiUrl: 'https://api.built.example.com' },
    { page: 'https://nexus.example.com', nexusEnv: 'staging' },
    { page: 'http://10.0.0.5:3042', nexusApiUrl: 'http://10.0.0.5:9879' },
  ];

  async function browserApiUrl(c: Case): Promise<string> {
    const url = new URL(c.page);
    vi.stubEnv('NEXUS_API_URL', '');
    vi.stubEnv('NEXT_PUBLIC_API_URL', c.publicApiUrl ?? '');
    vi.stubEnv('NEXUS_ENV', c.nexusEnv ?? '');
    const { serverRuntimeConfig } = await import('./server-runtime-config');
    // The layout computes the config on the server, where NEXUS_API_URL is set.
    const runtime = serverRuntimeConfig({ ...process.env, NEXUS_API_URL: c.nexusApiUrl ?? '' });
    // The bundle carries NEXT_PUBLIC_* only.
    vi.stubGlobal('window', {
      location: { protocol: url.protocol, hostname: url.hostname, origin: url.origin },
      __NEXUS_RUNTIME_CONFIG__: runtime,
    });
    vi.resetModules();
    const { getApiUrl } = await import('./config');
    return getApiUrl();
  }

  for (const c of CASES) {
    it(`${c.page} with NEXUS_API_URL=${c.nexusApiUrl ?? '-'} NEXT_PUBLIC_API_URL=${c.publicApiUrl ?? '-'} NEXUS_ENV=${c.nexusEnv ?? '-'}`, async () => {
      const api = new URL(await browserApiUrl(c)).origin;
      vi.unstubAllGlobals();
      vi.stubEnv('NODE_ENV', 'production');
      vi.stubEnv('NEXUS_API_URL', c.nexusApiUrl ?? '');
      const page = new URL(c.page);
      const req = new NextRequest(`http://${page.host}/workspace/w/chat`, {
        headers: { 'x-forwarded-proto': page.protocol.replace(':', ''), host: page.host },
      });
      req.cookies.set('nexus-auth-flag', 'true');
      const csp = directives(middleware(req).headers.get('content-security-policy') ?? '');
      expect(csp['connect-src']).toContain(api);
      expect(csp['connect-src']).toContain(api.replace(/^http/, 'ws'));
      // An http API is never upgraded to an https one that does not exist.
      if (api.startsWith('http:')) expect(csp['upgrade-insecure-requests']).toBeUndefined();
    });
  }

  it('https://nexus.localhost with the loopback API of .env.example allows api.localhost', () => {
    vi.stubEnv('NODE_ENV', 'production');
    vi.stubEnv('NEXUS_API_URL', 'http://127.0.0.1:9879');
    const req = new NextRequest('http://nexus.localhost/workspace/w/chat', {
      headers: { 'x-forwarded-proto': 'https', host: 'nexus.localhost' },
    });
    req.cookies.set('nexus-auth-flag', 'true');
    const csp = directives(middleware(req).headers.get('content-security-policy') ?? '');
    expect(csp['connect-src']).toEqual(expect.arrayContaining(['https://api.localhost', 'wss://api.localhost']));
  });

  it('https://localhost with a loopback http API keeps it reachable', () => {
    vi.stubEnv('NODE_ENV', 'production');
    vi.stubEnv('NEXUS_API_URL', 'http://127.0.0.1:9879');
    const req = new NextRequest('http://localhost/workspace/w/chat', {
      headers: { 'x-forwarded-proto': 'https', host: 'localhost' },
    });
    req.cookies.set('nexus-auth-flag', 'true');
    const csp = directives(middleware(req).headers.get('content-security-policy') ?? '');
    expect(csp['connect-src']).toEqual(expect.arrayContaining(['http://127.0.0.1:9879', 'ws://127.0.0.1:9879']));
    expect(csp['upgrade-insecure-requests']).toBeUndefined();
  });
});

describe('strictTransportSecurity', () => {
  it('is sent over https to a public host', () => {
    expect(strictTransportSecurity('https://nexus.example.com')).toBe('max-age=31536000');
    expect(strictTransportSecurity('http://nexus.example.com')).toBeNull();
    expect(strictTransportSecurity('https://nexus.localhost')).toBeNull();
  });
});

describe('newNonce', () => {
  it('is new on every request', () => {
    const a = newNonce();
    expect(a).toMatch(/^[A-Za-z0-9+/=]{20,}$/);
    expect(newNonce()).not.toBe(a);
  });
});

describe('isPagePath', () => {
  it('names the pages, not the server routes that set their own headers', () => {
    expect(isPagePath('/workspace/w/chat')).toBe(true);
    expect(isPagePath('/api/image-data')).toBe(false);
    expect(isPagePath('/app-html/m/a/index.html')).toBe(false);
  });
});

describe('middleware security headers (#904, G4)', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  function page(path: string, origin = 'https://nexus.example.com'): NextRequest {
    const req = new NextRequest(`${origin}${path}`);
    // Signed in, except on the login pages (which send a signed-in visitor on).
    if (!path.includes('login')) req.cookies.set('nexus-auth-flag', 'true');
    return req;
  }

  it('sends a nonce CSP and HSTS on every page, and the nonce to the page', () => {
    vi.stubEnv('NODE_ENV', 'production');
    vi.stubEnv('NEXUS_API_URL', 'https://api.nexus.example.com');
    for (const path of ['/workspace/w/chat', '/auth/login', '/org/acme/login', '/settings/general', '/org/acme/workspace/w/files']) {
      const response = middleware(page(path));
      const csp = response.headers.get('content-security-policy') ?? '';
      const nonce = /'nonce-([^']+)'/.exec(csp)?.[1];
      expect(nonce, path).toBeTruthy();
      expect(csp).toContain("frame-ancestors 'none'");
      expect(csp).toContain('https://api.nexus.example.com');
      expect(response.headers.get('strict-transport-security'), path).toBe('max-age=31536000');
      // Next reads the request's policy to put the nonce on its own scripts; the layout reads x-nonce.
      expect(response.headers.get('x-middleware-request-x-nonce'), path).toBe(nonce);
      expect(response.headers.get('x-middleware-request-content-security-policy'), path).toBe(csp);
    }
  });

  it('sends HSTS behind a TLS proxy, from the host and scheme it forwards', () => {
    vi.stubEnv('NODE_ENV', 'production');
    const req = new NextRequest('http://localhost:3000/workspace/w/chat', {
      headers: { 'x-forwarded-proto': 'https', 'x-forwarded-host': 'nexus.example.com' },
    });
    req.cookies.set('nexus-auth-flag', 'true');
    const response = middleware(req);
    expect(response.headers.get('strict-transport-security')).toBe('max-age=31536000');
    // The API is derived from the public host when none is configured.
    expect(response.headers.get('content-security-policy')).toContain('wss://api.nexus.example.com');
  });

  it('sends a new nonce on every request', () => {
    vi.stubEnv('NODE_ENV', 'production');
    const a = middleware(page('/workspace/w/chat')).headers.get('content-security-policy');
    const b = middleware(page('/workspace/w/chat')).headers.get('content-security-policy');
    expect(a).not.toBe(b);
  });

  it('sends it in development too', () => {
    vi.stubEnv('NODE_ENV', 'development');
    const response = middleware(page('/workspace/w/chat', 'http://localhost:3000'));
    expect(response.headers.get('content-security-policy')).toContain("'unsafe-eval'");
    expect(response.headers.get('strict-transport-security')).toBeNull();
  });

  it('leaves the server routes their own headers', () => {
    vi.stubEnv('NODE_ENV', 'production');
    const req = page('/api/image-data?url=x');
    req.cookies.set('nexus-web-pass-until', '1');
    expect(middleware(req).headers.get('content-security-policy')).toBeNull();
  });
});

describe('next.config.js headers (#904, G4, Gn6)', () => {
  const config = require('../../next.config.js');

  it('does not say it is Next.js', () => {
    expect(config.poweredByHeader).toBe(false);
  });

  it('sends nosniff, a referrer policy and no framing on every path', async () => {
    const rules: { source: string; headers: { key: string; value: string }[] }[] = await config.headers();
    const all = rules.find(rule => rule.source === '/(.*)');
    expect(all).toBeDefined();
    const headers = Object.fromEntries(all!.headers.map(h => [h.key.toLowerCase(), h.value]));
    expect(headers['x-content-type-options']).toBe('nosniff');
    expect(headers['referrer-policy']).toBe('strict-origin-when-cross-origin');
    expect(headers['x-frame-options']).toBe('SAMEORIGIN');
  });
});
