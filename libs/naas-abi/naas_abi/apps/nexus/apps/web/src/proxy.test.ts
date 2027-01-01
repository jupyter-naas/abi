import { afterEach, describe, expect, it } from 'vitest';
import { NextRequest } from 'next/server';

import { config, proxy } from './proxy';
import { LEGACY_WORKSPACE_SETTINGS_SLUGS } from './app/settings/lib/tables';
import { PLATFORM_SETTINGS_SECTIONS } from './app/settings/lib/redirects';

function requestFor(pathname: string, cookies: Record<string, string> = {}): NextRequest {
  const url = `https://nexus.example.com${pathname}`;
  const req = new NextRequest(url);
  for (const [name, value] of Object.entries(cookies)) {
    req.cookies.set(name, value);
  }
  return req;
}

describe('proxy auth redirects', () => {
  const originalNodeEnv = process.env.NODE_ENV;

  afterEach(() => {
    process.env.NODE_ENV = originalNodeEnv;
  });

  it('no longer treats the retired login pages as auth routes', () => {
    process.env.NODE_ENV = 'production';

    for (const path of ['/auth/register', '/auth/magic-link', '/auth/forgot-password']) {
      const response = proxy(requestFor(path, { 'nexus-auth-flag': 'true' }));
      expect(response.headers.get('location')).toBeNull();
    }
  });

  it('sends a visitor with no auth cookie from a protected route to the login', () => {
    process.env.NODE_ENV = 'production';

    const response = proxy(requestFor('/workspace/w/chat'));
    expect(response.status).toBe(307);
    expect(response.headers.get('location')).toContain('/auth/login?redirect=');
  });

  it('sends a visitor with no auth cookie from the inbox to the login', () => {
    process.env.NODE_ENV = 'production';

    const response = proxy(requestFor('/inbox'));
    expect(response.status).toBe(307);
    expect(response.headers.get('location')).toContain('/auth/login?redirect=%2Finbox');
    expect(proxy(requestFor('/inbox', { 'nexus-auth-flag': 'true' })).headers.get('location')).toBeNull();
  });

  it('lets anyone load the push service worker and the web app manifest', () => {
    process.env.NODE_ENV = 'production';

    for (const path of ['/sw.js', '/manifest.webmanifest']) {
      const response = proxy(requestFor(path));
      expect(response.headers.get('location')).toBeNull();
      expect(response.status).toBe(200);
    }
  });

  it('redirects the login when auth cookie is present when auth cookie is present', () => {
    process.env.NODE_ENV = 'production';

    const response = proxy(
      requestFor('/auth/login', { 'nexus-auth-flag': 'true' }),
    );
    expect(response.status).toBe(307);
    expect(response.headers.get('location')).toMatch(/\/workspace\/.+\/home$/);
  });

  it('serves Platform Settings instead of redirecting it to a workspace', () => {
    process.env.NODE_ENV = 'production';

    for (const path of [
      '/settings',
      '/settings/tables',
      '/settings/tables/users',
      '/settings/tables/users/user-1',
      '/settings/system',
      '/settings/activity',
      '/settings/activity/requests',
      '/settings/data/documents',
      '/settings/access/policies',
      '/settings/access/policies/builtin.owner',
      '/settings/users/usr_1',
      '/settings/features/datasets',
      '/settings/features/vectors',
      '/settings/features/agents',
      '/settings/features/apps',
      '/settings/features/orchestrations',
    ]) {
      const response = proxy(requestFor(path, { 'nexus-auth-flag': 'true' }));
      expect(response.headers.get('location')).toBeNull();
    }
  });

  it('requires sign-in for Platform Settings', () => {
    process.env.NODE_ENV = 'production';

    const response = proxy(requestFor('/settings/tables/users'));
    expect(response.headers.get('location')).toContain('/auth/login');
  });

  it('redirects an old table page to Nexus tables', () => {
    process.env.NODE_ENV = 'production';

    const cookies = { 'nexus-auth-flag': 'true' };
    const users = proxy(requestFor('/settings/workspace_members', cookies));
    expect(users.status).toBe(307);
    expect(users.headers.get('location')).toBe(
      'https://nexus.example.com/settings/tables/workspace_members',
    );
    const userRow = proxy(requestFor('/settings/users/user-1', cookies));
    expect(userRow.headers.get('location')).toBe('https://nexus.example.com/settings/tables/users/user-1');
    // The Users page itself: no redirect.
    expect(proxy(requestFor('/settings/users', cookies)).headers.get('location')).toBeNull();
    const secrets = proxy(requestFor('/settings/secrets_table/s-1', cookies));
    expect(secrets.headers.get('location')).toBe(
      'https://nexus.example.com/settings/tables/secrets/s-1',
    );
  });

  it('redirects the old Roles & permissions pages to the Access page or the person they opened', () => {
    process.env.NODE_ENV = 'production';

    const cookies = { 'nexus-auth-flag': 'true' };
    const at = (path: string) => proxy(requestFor(path, cookies)).headers.get('location');
    expect(at('/settings/roles?section=policies')).toBe('https://nexus.example.com/settings/access/policies');
    expect(at('/settings/roles?section=people&person=usr_1')).toBe('https://nexus.example.com/settings/users/usr_1');
    expect(at('/organizations/org-1/settings/roles?section=groups')).toBe(
      'https://nexus.example.com/organizations/org-1/settings/groups',
    );
    expect(at('/workspace/ws-1/settings/permissions?section=policies&policy=pol_1')).toBe(
      'https://nexus.example.com/workspace/ws-1/settings/policies/pol_1',
    );
    expect(at('/org/acme/workspace/ws-1/settings/permissions?section=people')).toBe(
      'https://nexus.example.com/org/acme/workspace/ws-1/settings/users',
    );
  });

  it('redirects the old System and Events pages into Platform Settings', () => {
    process.env.NODE_ENV = 'production';

    const cookies = { 'nexus-auth-flag': 'true' };
    const traces = proxy(
      requestFor('/workspace/ws-1/admin/system?tab=traces&trace=abc', cookies),
    );
    expect(traces.headers.get('location')).toBe(
      'https://nexus.example.com/settings/system/traces?trace=abc',
    );
    const access = proxy(requestFor('/org/acme/workspace/ws-1/admin/system?tab=access', cookies));
    expect(access.headers.get('location')).toBe('https://nexus.example.com/settings/access');
    const events = proxy(requestFor('/workspace/ws-1/admin/events', cookies));
    expect(events.headers.get('location')).toBe('https://nexus.example.com/settings/activity');
    const store = proxy(requestFor('/settings/activity/event-store?q=bus', cookies));
    expect(store.headers.get('location')).toBe('https://nexus.example.com/settings/activity?q=bus&view=types');
    const oldEvents = proxy(requestFor('/settings/activity/events?event=e1', cookies));
    expect(oldEvents.headers.get('location')).toBe('https://nexus.example.com/settings/activity?event=e1');
    const data = proxy(requestFor('/settings/system/data?service=cache', cookies));
    expect(data.headers.get('location')).toBe('https://nexus.example.com/settings/data/cache');
  });

  it('sends the old Access › Datasets and Vectors pages to Features (#1911)', () => {
    process.env.NODE_ENV = 'production';

    const response = proxy(requestFor('/settings/access/datasets?org=org-1', { 'nexus-auth-flag': 'true' }));
    expect(response.headers.get('location')).toBe('https://nexus.example.com/settings/features/datasets?org=org-1');
  });

  it('keeps sending the bare /settings/features, a workspace link, to the workspace', () => {
    process.env.NODE_ENV = 'production';

    const response = proxy(requestFor('/settings/features', { 'nexus-auth-flag': 'true' }));
    expect(response.headers.get('location')).toMatch(/\/workspace\/.+\/settings\/features$/);
  });

  it('keeps redirecting legacy workspace settings links', () => {
    process.env.NODE_ENV = 'production';

    const response = proxy(
      requestFor('/settings/members', { 'nexus-auth-flag': 'true' }),
    );
    expect(response.headers.get('location')).toMatch(/\/workspace\/.+\/settings\/users$/);
  });

  it("sends a workspace's old Members address to Users, a person's page and the query kept", () => {
    process.env.NODE_ENV = 'production';
    const cookies = { 'nexus-auth-flag': 'true' };

    const list = proxy(requestFor('/workspace/ws-1/settings/members?added=1', cookies));
    expect(list.headers.get('location')).toBe('https://nexus.example.com/workspace/ws-1/settings/users?added=1');
    const person = proxy(requestFor('/workspace/ws-1/settings/members/usr_1', cookies));
    expect(person.headers.get('location')).toBe('https://nexus.example.com/workspace/ws-1/settings/users/usr_1');
    const org = proxy(requestFor('/org/acme/workspace/ws-1/settings/members/new', cookies));
    expect(org.headers.get('location')).toBe('https://nexus.example.com/org/acme/workspace/ws-1/settings/users/new');
  });

  it('redirects every legacy workspace settings link, even where a table shares the name', () => {
    process.env.NODE_ENV = 'production';

    // A slug Platform Settings now serves (General) is its page, not a legacy link.
    for (const slug of LEGACY_WORKSPACE_SETTINGS_SLUGS.filter((s) => !PLATFORM_SETTINGS_SECTIONS.includes(s))) {
      const response = proxy(
        requestFor(`/settings/${slug}`, { 'nexus-auth-flag': 'true' }),
      );
      // Members became Users.
      expect(response.headers.get('location')).toMatch(
        new RegExp(`/workspace/.+/settings/${slug === 'members' ? 'users' : slug}$`),
      );
    }
  });

  it('serves Platform Settings › General at /settings/general', () => {
    process.env.NODE_ENV = 'production';

    const response = proxy(requestFor('/settings/general', { 'nexus-auth-flag': 'true' }));
    expect(response.headers.get('location')).toBeNull();
  });

  it('serves Platform Settings › Drives at /settings/drives, no longer a workspace link', () => {
    process.env.NODE_ENV = 'production';

    const response = proxy(requestFor('/settings/drives', { 'nexus-auth-flag': 'true' }));
    expect(response.headers.get('location')).toBeNull();
  });
});

describe('proxy: routes that fetch for a page', () => {
  const originalNodeEnv = process.env.NODE_ENV;

  afterEach(() => {
    process.env.NODE_ENV = originalNodeEnv;
  });

  it('keeps callers without a web pass out, in every mode', async () => {
    for (const mode of ['production', 'development']) {
      process.env.NODE_ENV = mode;
      for (const path of ['/api/image-data', '/api/link-preview', '/api/maps/place', '/api/maps/firms']) {
        // The page's own flag is no pass: page script sets it.
        const response = proxy(requestFor(path, { 'nexus-auth-flag': 'true' }));
        expect(response.status, `${mode} ${path}`).toBe(401);
        expect(response.headers.get('cache-control')).toBe('private, no-store');
      }
      const withPass = proxy(requestFor('/api/image-data', { 'nexus-web-pass': 'abi_gk_a_b' }));
      expect(withPass.status).toBe(200);
      expect(withPass.headers.get('x-middleware-next')).toBe('1');
    }
  });
});

describe('proxy hands the page’s path to the language of the request (#2186)', () => {
  const forwarded = (response: Response) => response.headers.get('x-middleware-request-x-nexus-pathname');

  it('forwards the address the browser asked for, on a page, a rewrite and the sign-in pages', () => {
    process.env.NODE_ENV = 'production';
    const loggedIn = { 'nexus-auth-flag': 'true' };
    expect(forwarded(proxy(requestFor('/workspace/ws-1/home', loggedIn)))).toBe('/workspace/ws-1/home');
    // The org address is rewritten to /workspace/..., the header keeps what was asked.
    expect(forwarded(proxy(requestFor('/org/acme/workspace/ws-1/chat', loggedIn)))).toBe('/org/acme/workspace/ws-1/chat');
    expect(forwarded(proxy(requestFor('/org/acme/auth/login')))).toBe('/org/acme/auth/login');
    expect(forwarded(proxy(requestFor('/org/acme/login')))).toBe('/org/acme/login');
    expect(forwarded(proxy(requestFor('/organizations/org-1/settings/general', loggedIn)))).toBe('/organizations/org-1/settings/general');
  });

  it('is the path of this request: a client cannot choose it', () => {
    process.env.NODE_ENV = 'production';
    const request = new NextRequest('https://nexus.example.com/workspace/ws-1/home', {
      headers: { 'x-nexus-pathname': '/workspace/another/home' },
    });
    request.cookies.set('nexus-auth-flag', 'true');
    expect(forwarded(proxy(request))).toBe('/workspace/ws-1/home');
  });
});

describe('proxy: a bare /graph opens its page as an HTTP redirect (#2231)', () => {
  const location = (path: string) =>
    proxy(requestFor(path, { 'nexus-auth-flag': 'true' })).headers.get('location');

  // The paths it matches are graph/redirect.test.ts's: here, that the proxy answers them.
  it('redirects /graph and leaves the graph pages alone', () => {
    expect(location('/workspace/ws-1/graph?view=create-graph')).toBe('https://nexus.example.com/workspace/ws-1/graph/create-graph');
    expect(location('/workspace/ws-1/graph/explorer?view=instances')).toBeNull();
  });
});

describe('proxy matcher: /app-html/ requests keep their whole body', () => {
  // Next compiles a matcher to an anchored expression; this one is a single group.
  const matched = (pathname: string) =>
    config.matcher.some((matcher) => new RegExp(`^${matcher}$`).test(pathname));

  // Next copies the body of a request the proxy runs for, and keeps only the first 10 MB of it.
  it('leaves out the files and the API of the bundled apps', () => {
    for (const path of ['/app-html/m/a/api/x', '/app-html/m/a/index.html', '/app-html/remote/m/a/index.html']) {
      expect(matched(path), path).toBe(false);
    }
  });

  it('still runs for the pages and for the routes that need a sign-in', () => {
    for (const path of [
      '/',
      '/app-html',
      '/app-htmlx/a',
      '/apps',
      '/workspace/w/apps',
      '/workspace/w/app-html/x',
      '/org/o/workspace/w/home',
      '/api/maps/x',
    ]) {
      expect(matched(path), path).toBe(true);
    }
  });

  it('still leaves out the static files', () => {
    for (const path of ['/_next/static/chunks/a.js', '/_next/image', '/favicon.ico', '/logo.svg']) {
      expect(matched(path), path).toBe(false);
    }
  });
});
