/**
 * A data read is bounded (#2065): a GET the API or the network never answers ends with
 * `ReadTimeoutError` after `READ_TIMEOUT_MS`, so the page reaches its error state and its
 * Try again. The bound covers the wait for the answer, not the reading of its body; writes are not
 * bounded (a write cut short may still land); reads known to be long name a longer bound.
 */
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LONG_READ_TIMEOUT_MS, READ_TIMEOUT_MS, ReadTimeoutError, authFetch, useAuthStore } from './auth';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

/** A fetch nobody answers: it ends only when its signal aborts, as the browser's does. */
const unanswered = (_input: unknown, init?: RequestInit) =>
  new Promise<Response>((_resolve, reject) => {
    const abort = () => reject(init?.signal?.reason ?? new DOMException('The operation was aborted.', 'AbortError'));
    if (init?.signal?.aborted) abort();
    else init?.signal?.addEventListener('abort', abort);
  });

/** Whether a promise has settled, without waiting for it. */
function track<T>(promise: Promise<T>) {
  const state = { settled: false, value: undefined as unknown };
  promise.then(
    (value) => Object.assign(state, { settled: true, value }),
    (error) => Object.assign(state, { settled: true, value: error }),
  );
  return state;
}

// authFetch loads the network activity store on its first call: loaded here, outside the timings.
beforeAll(async () => {
  await import('./network-activity');
});

/** Until the request is on the wire: the bound starts there. */
async function sent() {
  for (let i = 0; i < 100 && vi.mocked(fetch).mock.calls.length === 0; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  expect(fetch).toHaveBeenCalled();
}

beforeEach(() => {
  // Only the bound's timers: the rest (module loading) runs as usual.
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
  useAuthStore.setState({
    csrfToken: 'csrf-1',
    isAuthenticated: true,
    user: { id: '1', email: 'test@example.test', name: 'Test', createdAt: new Date() },
  });
  vi.stubGlobal('document', { cookie: '' });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('authFetch bounds its reads (#2065)', () => {
  it('ends a read nobody answers with ReadTimeoutError, after the bound and not before', async () => {
    vi.stubGlobal('fetch', vi.fn(unanswered));
    const read = track(authFetch('/api/ontology/ontologies?workspace_id=ws-1'));
    await sent();
    await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS - 1);
    expect(read.settled).toBe(false);
    await vi.advanceTimersByTimeAsync(1);
    expect(read.settled).toBe(true);
    expect(read.value).toBeInstanceOf(ReadTimeoutError);
    expect((read.value as Error).message).toContain('did not answer');
  });

  it('does not bound a write', async () => {
    vi.stubGlobal('fetch', vi.fn(unanswered));
    const write = track(authFetch('/api/workspaces', { method: 'POST', body: '{}' }));
    await sent();
    await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS * 3);
    expect(write.settled).toBe(false);
  });

  it('gives a read known to be long the bound named where it is made', async () => {
    vi.stubGlobal('fetch', vi.fn(unanswered));
    const read = track(authFetch('/api/graph/export?format=ttl', {}, { timeoutMs: LONG_READ_TIMEOUT_MS }));
    await sent();
    await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS * 2);
    expect(read.settled).toBe(false);
    await vi.advanceTimersByTimeAsync(LONG_READ_TIMEOUT_MS);
    expect(read.value).toBeInstanceOf(ReadTimeoutError);
  });

  it('bounds the wait for the answer, not the reading of its body', async () => {
    let signal: AbortSignal | undefined;
    vi.stubGlobal('fetch', vi.fn(async (_input: unknown, init?: RequestInit) => {
      signal = init?.signal ?? undefined;
      return new Response('{}', { status: 200 });
    }));
    const response = await authFetch('/api/workspaces');
    await vi.advanceTimersByTimeAsync(READ_TIMEOUT_MS * 2);
    expect(response.status).toBe(200);
    expect(signal?.aborted).toBe(false);
  });

  it("still ends when the caller's own signal aborts, as an abort", async () => {
    vi.stubGlobal('fetch', vi.fn(unanswered));
    const controller = new AbortController();
    const read = track(authFetch('/api/workspaces', { signal: controller.signal }));
    await sent();
    controller.abort();
    await vi.advanceTimersByTimeAsync(0);
    expect(read.settled).toBe(true);
    expect(read.value).not.toBeInstanceOf(ReadTimeoutError);
    expect((read.value as Error).name).toBe('AbortError');
  });

  it("adds nothing to the caller's signal, which a poll reuses for every read", async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 200 })));
    const controller = new AbortController();
    const added = vi.spyOn(controller.signal, 'addEventListener');
    for (let i = 0; i < 20; i += 1) await authFetch('/api/workspaces/ws-1/orchestrations/failures', { signal: controller.signal });
    expect(added).not.toHaveBeenCalled();
  });
});
