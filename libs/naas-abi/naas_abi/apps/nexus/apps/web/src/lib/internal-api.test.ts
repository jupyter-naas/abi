import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { type FailureBackoff, fetchPublicJson, nexusInternalApiBase } from './internal-api';

const VARS = ['NEXUS_INTERNAL_API_URL', 'NEXUS_API_URL', 'NEXT_PUBLIC_API_URL'] as const;

beforeEach(() => {
  for (const name of VARS) vi.stubEnv(name, '');
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe('nexusInternalApiBase', () => {
  it('takes the first variable that is set and not empty, else the local API', () => {
    expect(nexusInternalApiBase()).toBe('http://localhost:9879');
    vi.stubEnv('NEXT_PUBLIC_API_URL', 'api.example:9879/');
    expect(nexusInternalApiBase()).toBe('http://api.example:9879');
    vi.stubEnv('NEXUS_API_URL', 'https://b.example/');
    expect(nexusInternalApiBase()).toBe('https://b.example');
    vi.stubEnv('NEXUS_INTERNAL_API_URL', 'http://a.example');
    expect(nexusInternalApiBase()).toBe('http://a.example');
  });
});

describe('fetchPublicJson', () => {
  const options = (backoff: FailureBackoff) => ({ revalidate: 60, timeoutMs: 2000, backoff });

  it('reads the route with a revalidate window and a timeout', async () => {
    const fetcher = vi.fn(async () => Response.json({ a: 1 }));
    vi.stubGlobal('fetch', fetcher);
    expect(await fetchPublicJson('/api/x', options({ ms: 10_000, failedAt: 0 }))).toEqual({ a: 1 });
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit & { next?: unknown }];
    expect(url).toBe('http://localhost:9879/api/x');
    expect(init.next).toEqual({ revalidate: 60 });
    expect(init.signal).toBeInstanceOf(AbortSignal);
  });

  it('answers null on a failure and skips the API for the caller’s backoff only', async () => {
    const fetcher = vi.fn(async () => new Response('boom', { status: 500 }));
    vi.stubGlobal('fetch', fetcher);
    const mine: FailureBackoff = { ms: 10_000, failedAt: 0 };
    expect(await fetchPublicJson('/api/x', options(mine))).toBeNull();
    expect(mine.failedAt).toBeGreaterThan(0);
    expect(await fetchPublicJson('/api/x', options(mine))).toBeNull();
    expect(fetcher).toHaveBeenCalledTimes(1);
    // Another caller's backoff is its own.
    fetcher.mockImplementationOnce(async () => Response.json({ ok: true }));
    expect(await fetchPublicJson('/api/y', options({ ms: 10_000, failedAt: 0 }))).toEqual({ ok: true });
  });
});
