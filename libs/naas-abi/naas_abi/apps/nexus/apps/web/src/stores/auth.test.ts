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
      .mockResolvedValue(response(200, { status: 'logged out' })); // logout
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
    useAuthStore.getState().logout();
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
    useAuthStore.getState().logout();
    // With a window, this host's own web pass is dropped too: find the logout among them.
    const logout = vi.mocked(fetch).mock.calls.find(([url]) => String(url).endsWith('/api/auth/oidc/logout'));
    expect(logout).toBeDefined();
    const [, init] = logout!;
    expect(init?.keepalive).toBe(true);
    expect(JSON.parse(String(init?.body))).toEqual({ push_endpoint: endpoint });
    expect((init?.headers as Record<string, string>)['Content-Type']).toBe('application/json');
  });
});
