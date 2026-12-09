import { describe, expect, it, vi } from 'vitest';
import { AgentSessionApiError } from './api';
import { followSession, parseSseFrames, readWithRetry, retryDelay, type FollowDeps } from './stream';
import type { SessionEvent } from './types';

function frame(seq: number, kind = 'text', data: Record<string, unknown> = { role: 'agent', text: `t${seq}` }): string {
  const event = { session_id: 's1', seq, at: 'x', kind, turn_id: 't1', data };
  return `id: ${seq}\nevent: ${kind}\ndata: ${JSON.stringify(event)}\n\n`;
}

/** A response whose body gives `chunks`, then ends (or stays open until aborted). */
function streamResponse(chunks: string[], { hang = false, signal }: { hang?: boolean; signal?: AbortSignal } = {}): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      if (!hang) controller.close();
      else signal?.addEventListener('abort', () => controller.error(new DOMException('aborted', 'AbortError')));
    },
  });
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}

function deps(responses: ((init: RequestInit) => Response)[], sleeps: number[] = []): FollowDeps & { calls: RequestInit[]; urls: string[] } {
  const calls: RequestInit[] = [];
  const urls: string[] = [];
  return {
    calls,
    urls,
    fetch: vi.fn(async (url: string, init: RequestInit) => {
      calls.push(init);
      urls.push(url);
      const next = responses.shift();
      if (!next) throw new TypeError('network down');
      return next(init);
    }),
    withAuth: async (init) => init,
    apiUrl: () => 'https://api.test',
    sleep: async (ms) => {
      sleeps.push(ms);
    },
  };
}

const header = (init: RequestInit, name: string) => new Headers(init.headers).get(name);

describe('parseSseFrames', () => {
  it('keeps id, event and data, and skips comments', () => {
    const { frames, rest } = parseSseFrames(': open\n\nid: 1\nevent: text\ndata: {"a":1}\n\n: keep-alive\n\nid: 2\ndata: x');
    expect(frames).toEqual([{ id: '1', event: 'text', data: '{"a":1}' }]);
    expect(rest).toBe('id: 2\ndata: x');
  });

  it('joins data lines and reads CRLF', () => {
    const { frames } = parseSseFrames('data: a\r\ndata: b\r\n\r\n');
    expect(frames).toEqual([{ id: null, event: null, data: 'a\nb' }]);
  });
});

describe('followSession', () => {
  it('reads frames split across chunks', async () => {
    const all = frame(1) + ': keep-alive\n\n' + frame(2);
    const parts = [all.slice(0, 7), all.slice(7, 40), all.slice(40, 90), all.slice(90)];
    const controller = new AbortController();
    const seen: number[] = [];
    const d = deps([() => streamResponse(parts), () => streamResponse([], { hang: true, signal: controller.signal })]);
    const done = followSession({
      sessionId: 's1',
      signal: controller.signal,
      deps: d,
      onEvent: (event) => {
        seen.push(event.seq);
        if (event.seq === 2) setTimeout(() => controller.abort(), 0);
      },
    });
    await done;
    expect(seen).toEqual([1, 2]);
    expect(header(d.calls[0], 'Accept')).toBe('text/event-stream');
    expect(header(d.calls[0], 'Last-Event-ID')).toBeNull();
  });

  it('reconnects after a drop with Last-Event-ID set to the last seq', async () => {
    const controller = new AbortController();
    const seen: number[] = [];
    const sleeps: number[] = [];
    const d = deps(
      [
        () => streamResponse([frame(1), frame(2)]),
        // The service sends seq 2 again (a replay): it is dropped.
        () => streamResponse([frame(2), frame(3)]),
        () => streamResponse([], { hang: true, signal: controller.signal }),
      ],
      sleeps,
    );
    await followSession({
      sessionId: 's1',
      signal: controller.signal,
      deps: d,
      onEvent: (event: SessionEvent) => {
        seen.push(event.seq);
        if (event.seq === 3) setTimeout(() => controller.abort(), 0);
      },
    });
    expect(seen).toEqual([1, 2, 3]);
    expect(header(d.calls[1], 'Last-Event-ID')).toBe('2');
    expect(d.urls[1]).toContain('after_seq=2');
    expect(sleeps[0]).toBe(1000);
  });

  it('waits longer after each try that gets nothing, up to 30 s', async () => {
    expect([1, 2, 3, 4, 5, 6, 7].map(retryDelay)).toEqual([1000, 2000, 4000, 8000, 16000, 30000, 30000]);
    const controller = new AbortController();
    const sleeps: number[] = [];
    const d = deps([], sleeps);
    d.sleep = async (ms) => {
      sleeps.push(ms);
      if (sleeps.length === 3) controller.abort();
    };
    await followSession({ sessionId: 's1', signal: controller.signal, deps: d, onEvent: () => undefined });
    expect(sleeps).toEqual([1000, 2000, 4000]);
  });

  it('stops on abort, with no new try', async () => {
    const controller = new AbortController();
    const d = deps([() => streamResponse([frame(1)], { hang: true, signal: controller.signal })]);
    const states: string[] = [];
    const done = followSession({
      sessionId: 's1',
      signal: controller.signal,
      deps: d,
      onEvent: () => setTimeout(() => controller.abort(), 0),
      onState: (state) => states.push(state),
    });
    await done;
    expect(d.fetch).toHaveBeenCalledTimes(1);
    expect(states.at(-1)).toBe('ended');
  });

  it('ends after the last event of a closed session', async () => {
    const controller = new AbortController();
    const seen: number[] = [];
    const d = deps([() => streamResponse([frame(1), frame(2, 'status', { state: 'closed', detail: null })])]);
    await followSession({ sessionId: 's1', signal: controller.signal, deps: d, onEvent: (e) => seen.push(e.seq) });
    expect(seen).toEqual([1, 2]);
    expect(d.fetch).toHaveBeenCalledTimes(1);
  });

  it("follows another stream of the events (a work run's), and stops at its end message", async () => {
    const controller = new AbortController();
    const seen: number[] = [];
    const end = `event: end\ndata: ${JSON.stringify({ run_id: 'r1' })}\n\n`;
    // The stream stays open after `end`: the follower lets it go, with no new try.
    const d = deps([(init) => streamResponse([frame(1), frame(2), end], { hang: true, signal: init.signal ?? undefined })]);
    await followSession({
      sessionId: 's1',
      path: '/api/work/tasks/7/runs/r1/events',
      signal: controller.signal,
      deps: d,
      onEvent: (e) => seen.push(e.seq),
    });
    expect(seen).toEqual([1, 2]);
    expect(d.urls).toEqual(['https://api.test/api/work/tasks/7/runs/r1/events?after_seq=0']);
    expect(d.fetch).toHaveBeenCalledTimes(1);
  });

  it('gives up on a 404', async () => {
    const controller = new AbortController();
    const d = deps([() => new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 })]);
    await expect(
      followSession({ sessionId: 's1', signal: controller.signal, deps: d, onEvent: () => undefined }),
    ).rejects.toMatchObject({ kind: 'not_found' } satisfies Partial<AgentSessionApiError>);
    expect(d.fetch).toHaveBeenCalledTimes(1);
  });
});

describe('readWithRetry', () => {
  it('tries again after a 5xx or a network error, with the stream backoff', async () => {
    const sleeps: number[] = [];
    const retries: number[] = [];
    const read = vi
      .fn<(signal: AbortSignal) => Promise<string>>()
      .mockRejectedValueOnce(new AgentSessionApiError('other', 502, 'Bad gateway'))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockRejectedValueOnce(new AgentSessionApiError('unavailable', 503, 'Restarting'))
      .mockResolvedValueOnce('the session');
    const value = await readWithRetry(read, {
      signal: new AbortController().signal,
      onRetry: (n) => retries.push(n),
      sleep: async (ms) => {
        sleeps.push(ms);
      },
    });
    expect(value).toBe('the session');
    expect(read).toHaveBeenCalledTimes(4);
    expect(retries).toEqual([1, 2, 3]);
    expect(sleeps).toEqual([1000, 2000, 4000]);
  });

  it('does not try again after a 404, a 403 or a 422', async () => {
    for (const [kind, status] of [['not_found', 404], ['forbidden', 403], ['invalid', 422]] as const) {
      const read = vi.fn(async () => {
        throw new AgentSessionApiError(kind, status, 'no');
      });
      const sleep = vi.fn(async () => undefined);
      await expect(readWithRetry(read, { signal: new AbortController().signal, sleep })).rejects.toMatchObject({ kind });
      expect(read).toHaveBeenCalledTimes(1);
      expect(sleep).not.toHaveBeenCalled();
    }
  });

  it('stops when the page goes', async () => {
    const controller = new AbortController();
    const read = vi.fn(async () => {
      throw new TypeError('Failed to fetch');
    });
    const value = await readWithRetry(read, {
      signal: controller.signal,
      sleep: async () => controller.abort(),
    });
    expect(value).toBeUndefined();
    expect(read).toHaveBeenCalledTimes(1);
  });
});
