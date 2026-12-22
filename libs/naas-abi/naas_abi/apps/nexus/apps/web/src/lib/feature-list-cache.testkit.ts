/**
 * Test helpers for the stores on `lib/feature-list-cache.ts`: a fake API behind the real
 * `authFetch`, a signed-in session the resource cache keeps answers for, and its clock.
 * Each test file still mocks `@/lib/config` (`getApiUrl: () => FAKE_API`).
 */
import { vi } from 'vitest';
import { clearResources, useResourceCache } from '@/lib/resource-cache';
import { clearViewFlag } from '@/lib/view-flag';
import { useAuthStore, type User } from '@/stores/auth';

export const FAKE_API = 'https://api.example.test';

export type FakeRoute = (request: { method: string; path: string; url: URL; body: unknown }) => Response | Promise<Response> | undefined;

/** What the browser asked the API, as "METHOD /path?query" (the session read left out). */
export function fakeApi(route: FakeRoute): { calls: string[] } {
  const record = { calls: [] as string[] };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const url = new URL(input, FAKE_API);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url.pathname === '/api/auth/oidc/session') {
        const user = useAuthStore.getState().user;
        return Response.json({ user, view: null, provider: 'idp', csrf_token: useAuthStore.getState().csrfToken });
      }
      record.calls.push(`${method} ${url.pathname}${url.search}`);
      const body = typeof init.body === 'string' ? safeJson(init.body) : init.body;
      return (await route({ method, path: url.pathname, url, body })) ?? Response.json({});
    }),
  );
  return record;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

const person = (id: string): User => ({ id, email: `${id}@example.invalid`, name: id, createdAt: new Date() });

/** Sign `id` in: the resource cache keeps answers for this session from now on. */
export function signIn(id: string): void {
  clearViewFlag();
  useAuthStore.setState({ user: person(id), csrfToken: `csrf-${id}`, isAuthenticated: true, view: null, viewer: null });
}

/** A controllable clock for the resource cache's TTLs. */
export function cacheClock(start = 1_000_000): { advance: (ms: number) => void } {
  let time = start;
  useResourceCache.setState({ now: () => time });
  return { advance: (ms) => (time += ms) };
}

/** Before each test: no answer kept, signed in as `one`, a fresh clock. */
export function freshFeatureCache(user = 'one'): { advance: (ms: number) => void } {
  signIn(user);
  clearResources();
  return cacheClock();
}

/** Lets pending promise callbacks run. */
export const settle = () => new Promise((resolve) => setTimeout(resolve, 0));
