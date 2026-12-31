import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { authFetch, useAuthStore } from './auth';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
const response = (status: number, body = {}) => new Response(JSON.stringify(body), { status });
const SESSION = {
  user: { id: '1', email: 'test@example.test', name: 'Test' },
  csrf_token: 'csrf-1',
};
const session = () => useAuthStore.setState({
  csrfToken: 'csrf-1', isAuthenticated: true,
  user: { id: '1', email: 'test@example.test', name: 'Test', createdAt: new Date() },
});

beforeEach(() => {
  session();
  vi.stubGlobal('fetch', vi.fn());
  vi.stubGlobal('document', { cookie: '' });
});
afterEach(() => vi.unstubAllGlobals());

describe('session check', () => {
  it('re-reads the session the API holds', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(response(200, SESSION));
    expect(await useAuthStore.getState().checkAuth()).toBe(true);
    expect(vi.mocked(fetch).mock.calls[0][0]).toBe('https://api.example.test/api/auth/oidc/session');
    expect(useAuthStore.getState().csrfToken).toBe('csrf-1');
  });

  it.each([429, 500, 502, 503])('keeps the session after HTTP %s', async (status) => {
    vi.mocked(fetch).mockResolvedValue(response(status));
    expect(await useAuthStore.getState().checkAuth()).toBe(true);
    expect(useAuthStore.getState().isAuthenticated).toBe(true);
  });

  it('keeps the session when offline', async () => {
    vi.mocked(fetch).mockRejectedValueOnce(new TypeError('offline'));
    expect(await useAuthStore.getState().checkAuth()).toBe(true);
    expect(useAuthStore.getState().isAuthenticated).toBe(true);
  });

  it('ends the session the API no longer knows', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(response(401));
    expect(await useAuthStore.getState().checkAuth()).toBe(false);
    expect(useAuthStore.getState().isAuthenticated).toBe(false);
    expect(useAuthStore.getState().user).toBeNull();
  });
});

describe('authFetch', () => {
  it('keeps the session when the API fails after a 401 re-read', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(response(401)).mockResolvedValueOnce(response(503));
    expect((await authFetch('/api/workspaces')).status).toBe(401);
    expect(useAuthStore.getState().isAuthenticated).toBe(true);
  });

  it('ends the session when the API no longer knows it', async () => {
    vi.stubGlobal('window', { location: { pathname: '/workspace/w', href: '' } });
    vi.mocked(fetch)
      .mockResolvedValueOnce(response(401))
      .mockResolvedValueOnce(response(401)) // /session
      .mockResolvedValue(response(200)); // this host's web pass, dropped
    expect((await authFetch('/api/workspaces')).status).toBe(401);
    expect(useAuthStore.getState().isAuthenticated).toBe(false);
  });

  it('retries a request once the session is re-read', async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(response(401))
      .mockResolvedValueOnce(response(200, SESSION))
      .mockResolvedValueOnce(response(200));
    expect((await authFetch('/api/workspaces')).status).toBe(200);
    expect(fetch).toHaveBeenCalledTimes(3);
  });
});

describe('sign-out', () => {
  it('sends the logout at once, with keepalive, so it goes even when the page leaves right after', () => {
    vi.mocked(fetch).mockResolvedValue(response(200, { status: 'logged out' }));
    void useAuthStore.getState().logout();
    // Synchronously: no wait before the request starts.
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe('https://api.example.test/api/auth/oidc/logout');
    expect(init).toMatchObject({ method: 'POST', credentials: 'include', keepalive: true });
    expect((init?.headers as Record<string, string>)['X-CSRF-Token']).toBe('csrf-1');
  });

  it('names this browser’s push endpoint, so the server removes the device in the same request', () => {
    const endpoint = 'https://fcm.googleapis.com/fcm/send/mine';
    const items = new Map([['nexus-push-endpoint', endpoint]]);
    vi.stubGlobal('navigator', { serviceWorker: { getRegistration: vi.fn(async () => undefined) } });
    vi.stubGlobal('window', {
      location: { pathname: '/workspace/w', href: '' },
      localStorage: {
        getItem: (key: string) => items.get(key) ?? null,
        setItem: (key: string, value: string) => void items.set(key, value),
        removeItem: (key: string) => void items.delete(key),
      },
    });
    vi.mocked(fetch).mockResolvedValue(response(200, { status: 'logged out' }));
    void useAuthStore.getState().logout();
    // With a window, this host's own web pass is dropped too: find the logout among them.
    const logout = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith('/api/auth/oidc/logout'));
    expect(logout).toBeDefined();
    const [, init] = logout!;
    expect(init?.keepalive).toBe(true);
    expect(JSON.parse(String(init?.body))).toEqual({ push_endpoint: endpoint });
    expect((init?.headers as Record<string, string>)['Content-Type']).toBe('application/json');
  });

  // The API's part: a session that ends once, only with its own CSRF token.
  const api = (token = 'csrf-1') => {
    const server = { open: true, token, calls: [] as string[], fails: {} as Record<string, () => Promise<Response>> };
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const path = String(input).replace('https://api.example.test/api/auth/oidc', '');
      server.calls.push(path);
      if (server.fails[path]) return server.fails[path]();
      if (path === '/session') {
        return server.open ? response(200, { ...SESSION, csrf_token: server.token }) : response(401);
      }
      if (!server.open) return response(200, { status: 'logged out', end_session_url: null });
      if (new Headers(init?.headers).get('X-CSRF-Token') !== server.token) return response(403);
      server.open = false;
      return response(200, { status: 'logged out', end_session_url: null });
    });
    return server;
  };
  const signedIn = () => useAuthStore.getState().isAuthenticated;

  it('gets the CSRF token first when the page has none yet, so a click right after the load ends the session', async () => {
    const server = api();
    useAuthStore.setState({ csrfToken: null });
    expect(await useAuthStore.getState().logout()).toBe('ended');
    expect(server.calls).toEqual(['/session', '/logout']);
    expect(server.open).toBe(false);
    expect(signedIn()).toBe(false);
  });

  it('tries once more with a new token after a 403', async () => {
    const server = api('csrf-2'); // another tab signed in again
    expect(await useAuthStore.getState().logout()).toBe('ended');
    expect(server.calls).toEqual(['/logout', '/session', '/logout']);
    expect(server.open).toBe(false);
    expect(signedIn()).toBe(false);
  });

  it('clears the page only once the API has ended the session', async () => {
    let answer!: (r: Response) => void;
    vi.mocked(fetch).mockImplementation(() => new Promise((resolve) => { answer = resolve; }));
    const out = useAuthStore.getState().logout();
    expect(useAuthStore.getState().logout()).toBe(out); // a second click waits for the same one
    await Promise.resolve();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(signedIn()).toBe(true);
    answer(response(200, { status: 'logged out' }));
    expect(await out).toBe('ended');
    expect(signedIn()).toBe(false);
  });

  it.each([
    ['refuses it twice', { '/logout': async () => response(403) }],
    ['fails', { '/logout': async () => response(503) }],
    ['does not answer', { '/logout': async () => { throw new TypeError('offline'); } }],
    ['gives no token', { '/logout': async () => response(403), '/session': async () => response(503) }],
  ])('keeps the person signed in when the API %s, and a later try works', async (_, fails) => {
    const server = api();
    server.fails = fails;
    expect(await useAuthStore.getState().logout()).toBe('failed');
    expect(signedIn()).toBe(true);
    expect(useAuthStore.getState().user?.id).toBe('1');
    expect(server.open).toBe(true);

    server.fails = {};
    expect(await useAuthStore.getState().logout()).toBe('ended');
    expect(server.open).toBe(false);
    expect(signedIn()).toBe(false);
  });

  it('is over when the answer was lost but the API no longer knows the session', async () => {
    const server = api();
    server.fails = { '/logout': async () => { server.open = false; throw new TypeError('connection lost'); } };
    expect(await useAuthStore.getState().logout()).toBe('ended');
    expect(signedIn()).toBe(false);
  });

  it('is over when the session had already ended', async () => {
    const server = api();
    server.open = false;
    useAuthStore.setState({ csrfToken: null });
    expect(await useAuthStore.getState().logout()).toBe('ended');
    expect(signedIn()).toBe(false);
  });

  it('is not undone by a session read that began before it', async () => {
    api();
    const fetchNow = vi.mocked(fetch).getMockImplementation()!;
    let late!: (r: Response) => void;
    vi.mocked(fetch).mockImplementationOnce(() => new Promise((resolve) => { late = resolve; }));
    const load = useAuthStore.getState().checkAuth(); // the page's load
    vi.mocked(fetch).mockImplementation(fetchNow);
    expect(await useAuthStore.getState().logout()).toBe('ended');
    late(response(200, SESSION));
    expect(await load).toBe(false);
    expect(signedIn()).toBe(false);
  });

  it('goes on to the provider when it has a session of its own', async () => {
    const location = { pathname: '/workspace/w', href: '' };
    vi.stubGlobal('window', { location });
    vi.mocked(fetch).mockResolvedValue(
      response(200, { status: 'logged out', end_session_url: 'https://idp.example.test/end' }),
    );
    expect(await useAuthStore.getState().logout()).toBe('leaving');
    expect(location.href).toBe('https://idp.example.test/end');
    expect(signedIn()).toBe(false);
  });

  // What is still open reads again when the page is cleared: its 401s end nothing more.
  const cleared = () => {
    const seen = { times: 0, signedIn: true };
    const stop = useAuthStore.subscribe((state) => {
      if (seen.signedIn !== state.isAuthenticated) seen.times += Number(!state.isAuthenticated);
      seen.signedIn = state.isAuthenticated;
      if (!state.isAuthenticated && ++reads <= 20) void authFetch('/api/organizations');
    });
    let reads = 0;
    return { seen, stop, reads: () => reads };
  };
  const settled = () => new Promise((resolve) => setTimeout(resolve, 50));

  it('does not clear the page again and again for the 401s after it', async () => {
    const location = { pathname: '/account/profile', href: '' };
    vi.stubGlobal('window', { location });
    vi.mocked(fetch).mockImplementation(async (input) =>
      String(input).endsWith('/logout') ? response(200, { status: 'logged out' }) : response(401),
    );
    const page = cleared();
    expect(await useAuthStore.getState().logout()).toBe('ended');
    await settled();
    page.stop();
    expect(page.reads()).toBe(1);
    expect(location.href).toBe(''); // the caller leaves the page, or the provider's sign-out does
  });

  it('is forgotten once, with one way to the sign-in page, when several requests get a 401', async () => {
    const hrefs: string[] = [];
    vi.stubGlobal('window', {
      location: { pathname: '/account/profile', set href(to: string) { hrefs.push(to); } },
    });
    vi.mocked(fetch).mockImplementation(async () => response(401));
    await Promise.all([authFetch('/api/organizations'), authFetch('/api/workspaces'), authFetch('/api/auth/me')]);
    await settled();
    expect(signedIn()).toBe(false);
    expect(hrefs).toEqual(['/auth/login']);
  });

  it('waits for an API that is slow at the provider, and still goes on to it', async () => {
    vi.useFakeTimers();
    try {
      const location = { pathname: '/workspace/w', href: '' };
      vi.stubGlobal('window', { location });
      vi.mocked(fetch).mockImplementation((input, init) => new Promise((resolve, reject) => {
        init?.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
        const slow = String(input).endsWith('/logout') ? 30_000 : 0;
        const body = slow ? { end_session_url: 'https://idp.example.test/end' } : {};
        setTimeout(() => resolve(response(slow ? 200 : 401, body)), slow);
      }));
      const out = useAuthStore.getState().logout();
      await vi.advanceTimersByTimeAsync(31_000);
      expect(await out).toBe('leaving');
      expect(location.href).toBe('https://idp.example.test/end');
    } finally {
      vi.useRealTimers();
    }
  });
});
