import { describe, expect, it } from 'vitest';
import {
  appBaseEmbedUrl,
  appIframeSandbox,
  applyDevAppUrl,
  isBundledAppHtmlUrl,
  parseDevAppUrls,
  REMOTE_APP_SANDBOX,
  remoteAppGrantUrl,
  remoteAppParts,
  pagesSsoAudience,
  portalSsoTokenRequest,
  resolveDevAppUrl,
  withAppHtmlAccessToken,
  withPagesSsoToken,
  withRemoteAppWorkspace,
  remoteGrantRenewDelayMs,
  portalPagesSsoEmbedUrl,
} from './app-html';

describe('app-html helpers', () => {
  it('detects bundled app-html URLs', () => {
    expect(isBundledAppHtmlUrl('/app-html/report/counter_uas/dashboard/')).toBe(true);
    expect(isBundledAppHtmlUrl('https://nexus.localhost/app-html/axi/devops/')).toBe(
      true,
    );
    expect(isBundledAppHtmlUrl('/workspace/primary/apps')).toBe(false);
  });

  it('appends token without dropping existing query params', () => {
    expect(
      withAppHtmlAccessToken(
        '/app-html/report/counter_uas/map/?report_date=2026-07-26',
        'abc.def',
      ),
    ).toBe(
      '/app-html/report/counter_uas/map/?report_date=2026-07-26&token=abc.def',
    );
    expect(
      withAppHtmlAccessToken('/app-html/report/counter_uas/dashboard/', 'tok'),
    ).toBe('/app-html/report/counter_uas/dashboard/?token=tok');
  });

  it('derives Pages SSO audience from an absolute portal URL', () => {
    expect(pagesSsoAudience('https://portal.example.com/login')).toBe(
      'portal.example.com',
    );
    expect(pagesSsoAudience('/app-html/example/web/')).toBe(null);
  });

  it('opens login.html when framing a portal root for SSO', () => {
    expect(portalPagesSsoEmbedUrl('http://127.0.0.1:8813/')).toBe(
      'http://127.0.0.1:8813/login.html',
    );
    expect(portalPagesSsoEmbedUrl('https://portal.example.com/app')).toBe(
      'https://portal.example.com/app',
    );
  });

  it('appends sso without dropping existing query params', () => {
    expect(
      withPagesSsoToken('https://portal.example.com/login', 'abc.def'),
    ).toBe('https://portal.example.com/login?sso=abc.def');
    expect(
      withPagesSsoToken(
        'https://portal.example.com/login?next=/',
        'tok',
      ),
    ).toBe('https://portal.example.com/login?next=/&sso=tok');
  });

  it('finds the module and app of a remote module app URL', () => {
    expect(remoteAppParts('/app-html/remote/acme.research/console/index.html?x=1')).toEqual({
      moduleId: 'acme.research',
      app: 'console',
      rest: 'index.html?x=1',
    });
    expect(remoteAppParts('https://nexus.localhost/app-html/remote/acme/console')).toEqual({
      moduleId: 'acme',
      app: 'console',
      rest: '',
    });
    expect(remoteAppParts('/app-html/remote/acme/console?x=1')).toEqual({
      moduleId: 'acme',
      app: 'console',
      rest: '?x=1',
    });
    expect(remoteAppParts('/app-html/remote/acme/console#top')).toEqual({
      moduleId: 'acme',
      app: 'console',
      rest: '#top',
    });
    expect(remoteAppParts('/app-html/report/counter_uas/dashboard/')).toBe(null);
    expect(remoteAppParts('https://portal.example.com/app')).toBe(null);
  });

  it('builds the grant URL on the API origin', () => {
    expect(
      remoteAppGrantUrl('https://api.example.com/', '/app-remote/g/acme/console/', 'index.html'),
    ).toBe('https://api.example.com/app-remote/g/acme/console/index.html');
    expect(remoteAppGrantUrl('https://api.example.com', '/app-remote/g/acme/console/', '?x=1')).toBe(
      'https://api.example.com/app-remote/g/acme/console/?x=1',
    );
  });

  it('never frames a remote module app with allow-same-origin', () => {
    const remote = appIframeSandbox('/app-html/remote/acme/console/index.html');
    expect(remote).toBe(REMOTE_APP_SANDBOX);
    expect(remote).not.toContain('allow-same-origin');
    expect(appIframeSandbox('/app-html/report/counter_uas/dashboard/')).toContain(
      'allow-same-origin',
    );
  });
});

describe('local dev catalog URLs', () => {
  const appId = 'acme.portal:site';
  const published = 'https://portal.example.com';

  it('keeps the manifest URL when the env map has no entry', () => {
    expect(resolveDevAppUrl(appId, published, { env: 'local' })).toBe(published);
    expect(resolveDevAppUrl(appId, published, { env: 'local', overrides: {} })).toBe(published);
  });

  it('keeps the manifest URL outside local, even when an override is set', () => {
    const overrides = { [appId]: 'http://localhost:9' };
    expect(resolveDevAppUrl(appId, published, { env: 'cloudflare', overrides })).toBe(published);
    expect(resolveDevAppUrl(appId, published, { env: 'staging', overrides })).toBe(published);
  });

  it('reads NEXUS_DEV_APP_URLS as catalog id to origin', () => {
    const raw = 'acme.portal:site=http://localhost:9, other.app=http://127.0.0.1:8080';
    expect(parseDevAppUrls(raw)).toEqual({
      'acme.portal:site': 'http://localhost:9',
      'other.app': 'http://127.0.0.1:8080',
    });
    expect(resolveDevAppUrl(appId, published, { env: 'local', overrides: parseDevAppUrls(raw) })).toBe(
      'http://localhost:9',
    );
  });

  it('drops the rewrite outside local nexus_env', () => {
    expect(
      applyDevAppUrl(appId, published, {
        env: 'cloudflare',
        overrides: { [appId]: 'http://localhost:9' },
      }),
    ).toBe(published);
  });
});

describe('the portal SSO request of an opened app', () => {
  const appId = 'acme.portal:site';
  const portal = { id: appId, portalSignIn: true };

  it('names the app and the host actually framed', () => {
    expect(portalSsoTokenRequest(portal, 'https://Portal.Example.com/login?x=1', 'ws-1')).toEqual({
      workspace_id: 'ws-1',
      audience: 'portal.example.com',
      app_id: appId,
    });
    const framed = resolveDevAppUrl(appId, 'https://portal.example.com', {
      env: 'local',
      overrides: { [appId]: 'http://localhost:9/' },
    });
    expect(portalSsoTokenRequest(portal, framed, 'ws-1')?.audience).toBe('localhost');
  });

  it('asks nothing for a bundled or remote app, or a URL that is no web origin', () => {
    expect(portalSsoTokenRequest({ id: 'acme.ops:map', portalSignIn: true }, '/app-html/acme/ops/map/index.html', 'ws-1')).toBeNull();
    expect(
      portalSsoTokenRequest({ id: 'remote/acme.research:console', portalSignIn: true }, '/app-html/remote/acme.research/console/', 'ws-1'),
    ).toBeNull();
    expect(
      portalSsoTokenRequest({ id: 'remote/acme.research:console', portalSignIn: true }, 'https://nexus.example.com/app-html/remote/acme.research/console/', 'ws-1'),
    ).toBeNull();
    expect(portalSsoTokenRequest(portal, 'mailto:someone@example.com', 'ws-1')).toBeNull();
    expect(portalSsoTokenRequest(portal, 'not a url', 'ws-1')).toBeNull();
  });

  it('asks nothing for an app without a portal sign-in', () => {
    const tool = { id: 'acme.tools:tool', portalSignIn: false };
    expect(portalSsoTokenRequest(tool, 'https://tool.example.com', 'ws-1')).toBeNull();
  });
});

describe('where an app opens', () => {
  const portal = { id: 'acme.portal:site', portalSignIn: true };
  const tool = { id: 'acme.tools:tool', portalSignIn: false };

  it('opens the login page of a portal with a sign-in, a dev origin included', () => {
    expect(appBaseEmbedUrl(portal, 'https://portal.example.com')).toBe('https://portal.example.com/login.html');
    expect(appBaseEmbedUrl(portal, 'http://localhost:9/')).toBe('http://localhost:9/login.html');
    expect(appBaseEmbedUrl(portal, 'https://portal.example.com/app')).toBe('https://portal.example.com/app');
  });

  it('opens any other external app at its exact address', () => {
    for (const url of ['https://tool.example.com', 'https://tool.example.com/', 'https://tool.example.com/?q=1#top']) {
      expect(appBaseEmbedUrl(tool, url)).toBe(url);
    }
  });

  it('keeps a bundled app on this origin, with or without a sign-in', () => {
    for (const app of [portal, tool]) {
      expect(appBaseEmbedUrl(app, 'https://nexus.example.com/app-html/acme/ops/map/index.html')).toBe(
        '/app-html/acme/ops/map/index.html',
      );
    }
  });
});

describe('remote app links name their workspace', () => {
  it('adds the workspace to a remote app catalog URL only', () => {
    expect(withRemoteAppWorkspace('/app-html/remote/acme.research/console/index.html', 'ws 1')).toBe(
      '/app-html/remote/acme.research/console/index.html?workspace_id=ws%201',
    );
    expect(withRemoteAppWorkspace('/app-html/remote/acme.research/console/?q=1#top', 'ws-1')).toBe(
      '/app-html/remote/acme.research/console/?q=1&workspace_id=ws-1#top',
    );
    expect(withRemoteAppWorkspace('/app-html/report/counter_uas/index.html', 'ws-1')).toBe(
      '/app-html/report/counter_uas/index.html',
    );
    expect(withRemoteAppWorkspace('/app-html/remote/acme.research/console/', '')).toBe(
      '/app-html/remote/acme.research/console/',
    );
  });
});

describe('remote app grant renewal', () => {
  it('reopens the app a minute before its grant expires', () => {
    expect(remoteGrantRenewDelayMs(8 * 3600)).toBe(8 * 3600 * 1000 - 60_000);
  });

  it('does not reload a live app within five minutes of opening it when the grant lasts longer', () => {
    expect(remoteGrantRenewDelayMs(6 * 60)).toBe(5 * 60_000);
    expect(remoteGrantRenewDelayMs(10 * 60)).toBe(9 * 60_000);
  });

  it('renews a short grant before it expires', () => {
    // remote_app_grant_expire_minutes can be 1: five minutes would be after expiry.
    expect(remoteGrantRenewDelayMs(60)).toBe(30_000);
    expect(remoteGrantRenewDelayMs(40)).toBe(20_000);
    expect(remoteGrantRenewDelayMs(300)).toBe(240_000);
  });

  it('schedules nothing without a lifetime', () => {
    expect(remoteGrantRenewDelayMs(undefined)).toBeNull();
    expect(remoteGrantRenewDelayMs(0)).toBeNull();
    expect(remoteGrantRenewDelayMs('soon')).toBeNull();
  });
});
