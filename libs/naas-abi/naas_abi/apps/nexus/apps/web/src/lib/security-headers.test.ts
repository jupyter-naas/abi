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
import { withScriptNonce } from './csp-nonce';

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

  it('loads font stylesheets from Google Fonts and Typekit only', () => {
    expect(csp['style-src']).toContain('https://fonts.googleapis.com');
    expect(csp['style-src']).toContain('https://use.typekit.net');
    expect(csp['style-src']).not.toContain('https:');
    expect(csp['font-src']).toContain('https://fonts.gstatic.com');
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
    expect(apiOriginFor('https://nexus.example.com', 'https://api.example.com/base/')).toBe('https://api.example.com');
  });

  it('derives the API host the browser does when none is configured', () => {
    expect(apiOriginFor('https://nexus.example.com', '')).toBe('https://api.nexus.example.com');
    expect(apiOriginFor('https://nexus.localhost', '')).toBe('https://api.localhost');
    expect(apiOriginFor('http://localhost:3000', '')).toBe('http://localhost:9879');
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

describe('withScriptNonce', () => {
  it('puts the page nonce on every script of a preview document', () => {
    const html = '<html><script>bridge()</script><SCRIPT src="https://x.test/a.js"></SCRIPT></html>';
    expect(withScriptNonce(html, 'n1')).toBe(
      '<html><script nonce="n1">bridge()</script><SCRIPT nonce="n1" src="https://x.test/a.js"></SCRIPT></html>',
    );
  });

  it('leaves the document as it is without a nonce', () => {
    expect(withScriptNonce('<script>1</script>', '')).toBe('<script>1</script>');
  });
});
