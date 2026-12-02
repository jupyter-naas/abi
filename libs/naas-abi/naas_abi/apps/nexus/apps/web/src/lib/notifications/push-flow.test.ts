import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/stores/auth', () => ({ authFetch: vi.fn() }));

import { base64UrlToUint8Array, releasePush, turnOnPush } from './push';

// A 65-byte P-256 point, base64url: the server's key, and another one (a key made again).
const SERVER_KEY = `BA${'A'.repeat(84)}`;
const OLD_KEY = `BB${'A'.repeat(84)}`;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

/** A browser subscription to `endpoint`, made with `key`. */
function subscription(endpoint: string, key: string) {
  return {
    endpoint,
    options: { applicationServerKey: base64UrlToUint8Array(key).buffer },
    unsubscribe: vi.fn(async () => true),
    toJSON: () => ({ endpoint, keys: { p256dh: 'p256dh-of-the-browser', auth: 'auth-of-the-browser' } }),
  };
}

type Subscription = ReturnType<typeof subscription>;

/** The browser: its service worker registration and push manager. */
function browser(existing: Subscription | null) {
  const state = { current: existing as Subscription | null, made: [] as Subscription[] };
  const pushManager = {
    getSubscription: vi.fn(async () => state.current),
    subscribe: vi.fn(async () => {
      const made = subscription(`https://fcm.googleapis.com/fcm/send/new-${state.made.length + 1}`, SERVER_KEY);
      state.made.push(made);
      state.current = made;
      return made;
    }),
  };
  const registration = { pushManager };
  vi.stubGlobal('Notification', { permission: 'granted', requestPermission: vi.fn(async () => 'granted') });
  vi.stubGlobal('navigator', {
    userAgent: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
    maxTouchPoints: 0,
    serviceWorker: {
      register: vi.fn(async () => registration),
      ready: Promise.resolve(registration),
      getRegistration: vi.fn(async () => registration),
    },
  });
  return { state, pushManager };
}

/** The server: the caller's devices, by endpoint. */
function server(devices: { id: string; endpoint: string; key: string }[]) {
  const calls: string[] = [];
  const fetcher = vi.fn(async (url: string, options: RequestInit = {}) => {
    const method = options.method ?? 'GET';
    calls.push(`${method} ${url.split('?')[0]}`);
    if (url.startsWith('/api/notifications/vapid-public-key')) return json({ key: SERVER_KEY });
    if (method === 'GET' && url.startsWith('/api/notifications/devices')) {
      const endpoint = new URLSearchParams(url.split('?')[1] ?? '').get('endpoint');
      return json({
        devices: devices.map((d) => ({
          id: d.id,
          label: 'Chrome on Linux',
          added_at: '2026-12-01T09:00:00Z',
          last_success_at: null,
          failures: 0,
          stale: d.key !== SERVER_KEY,
          current: d.endpoint === endpoint,
        })),
      });
    }
    if (method === 'DELETE') {
      const id = url.split('/').pop();
      const index = devices.findIndex((d) => d.id === id);
      if (index < 0) return json({ detail: 'Not Found' }, 404);
      devices.splice(index, 1);
      return new Response(null, { status: 204 });
    }
    if (method === 'POST' && url === '/api/notifications/devices') {
      const body = JSON.parse(String(options.body));
      devices.push({ id: `dev-${devices.length + 1}`, endpoint: body.endpoint, key: SERVER_KEY });
      return json({
        id: `dev-${devices.length}`,
        label: body.label,
        added_at: '2026-12-01T09:00:00Z',
        last_success_at: null,
        failures: 0,
        stale: false,
        current: true,
      });
    }
    return json({ detail: 'unexpected' }, 500);
  });
  return { fetcher, calls, devices };
}

beforeEach(() => {
  vi.unstubAllGlobals();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('turning push on', () => {
  it('takes a new endpoint when the browser holds a subscription that is not the caller’s', async () => {
    // Another person turned push on in this browser: their subscription is still there.
    const theirs = subscription('https://fcm.googleapis.com/fcm/send/theirs', SERVER_KEY);
    const { state, pushManager } = browser(theirs);
    const api = server([]); // the caller has no device for that endpoint

    await turnOnPush(api.fetcher);

    expect(theirs.unsubscribe).toHaveBeenCalledOnce();
    expect(pushManager.subscribe).toHaveBeenCalledOnce();
    expect(api.devices.map((d) => d.endpoint)).toEqual([state.made[0].endpoint]);
    expect(state.made[0].endpoint).not.toBe(theirs.endpoint);
  });

  it('uses the browser’s subscription again when it is the caller’s current device', async () => {
    const mine = subscription('https://fcm.googleapis.com/fcm/send/mine', SERVER_KEY);
    const { pushManager } = browser(mine);
    const api = server([{ id: 'dev-1', endpoint: mine.endpoint, key: SERVER_KEY }]);

    await turnOnPush(api.fetcher);

    expect(mine.unsubscribe).not.toHaveBeenCalled();
    expect(pushManager.subscribe).not.toHaveBeenCalled();
    expect(api.calls).toContain('POST /api/notifications/devices');
  });

  it('removes the old device and subscribes again after the server’s key changed', async () => {
    const old = subscription('https://fcm.googleapis.com/fcm/send/old', OLD_KEY);
    const { state } = browser(old);
    const api = server([{ id: 'dev-old', endpoint: old.endpoint, key: OLD_KEY }]);

    await turnOnPush(api.fetcher);

    expect(api.calls).toContain('DELETE /api/notifications/devices/dev-old');
    expect(old.unsubscribe).toHaveBeenCalledOnce();
    expect(api.devices.map((d) => d.endpoint)).toEqual([state.made[0].endpoint]);
  });
});

describe('signing out', () => {
  it('removes this browser’s device of the person signing out, then drops the subscription', async () => {
    const mine = subscription('https://fcm.googleapis.com/fcm/send/mine', SERVER_KEY);
    browser(mine);
    const api = server([
      { id: 'dev-1', endpoint: mine.endpoint, key: SERVER_KEY },
      { id: 'dev-2', endpoint: 'https://fcm.googleapis.com/fcm/send/phone', key: SERVER_KEY },
    ]);

    await releasePush(api.fetcher);

    expect(api.devices.map((d) => d.id)).toEqual(['dev-2']); // the phone keeps its push
    expect(mine.unsubscribe).toHaveBeenCalledOnce();
  });

  it('still drops the subscription when the server cannot be reached', async () => {
    const mine = subscription('https://fcm.googleapis.com/fcm/send/mine', SERVER_KEY);
    browser(mine);

    await releasePush(vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))));

    expect(mine.unsubscribe).toHaveBeenCalledOnce();
  });

  it('does nothing when this browser never turned push on', async () => {
    browser(null);
    const api = server([]);
    await releasePush(api.fetcher);
    expect(api.calls).toEqual([]);
  });
});
