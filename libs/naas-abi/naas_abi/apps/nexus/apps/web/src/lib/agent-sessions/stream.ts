/**
 * Follow a session's events over SSE (`GET /api/agent-sessions/{id}/stream`).
 *
 * `EventSource` cannot send the auth header, so this reads the stream with `fetch` and
 * `withAuth`. It is raw `fetch`, not `authFetch`: a stream that stays open must not keep
 * the network indicator busy. After a drop it connects again with `Last-Event-ID` set to
 * the last `seq` it got (1 s, then twice as long each time, up to 30 s): the service sends
 * every later event, so nothing is lost and nothing comes twice.
 */
import { getApiUrl } from '@/lib/config';
import { withAuth } from '@/stores/auth';
import { AGENT_SESSIONS_API, AgentSessionApiError, errorFromBody } from './api';
import type { SessionEvent } from './types';

export interface SseFrame {
  id: string | null;
  event: string | null;
  data: string;
}

/**
 * Complete frames of `buffer` (a blank line ends one) and the text after the last one.
 * Keeps `id`, `event` and `data` (data lines joined with a newline); skips comments
 * (`: keep-alive`) and frames with no data.
 */
export function parseSseFrames(buffer: string): { frames: SseFrame[]; rest: string } {
  const text = buffer.replace(/\r\n?/g, '\n');
  const blocks = text.split('\n\n');
  const rest = blocks.pop() ?? '';
  const frames: SseFrame[] = [];
  for (const block of blocks) {
    let id: string | null = null;
    let event: string | null = null;
    const data: string[] = [];
    for (const line of block.split('\n')) {
      if (!line || line.startsWith(':')) continue;
      const colon = line.indexOf(':');
      const field = colon < 0 ? line : line.slice(0, colon);
      let value = colon < 0 ? '' : line.slice(colon + 1);
      if (value.startsWith(' ')) value = value.slice(1);
      if (field === 'id') id = value;
      else if (field === 'event') event = value;
      else if (field === 'data') data.push(value);
    }
    if (data.length > 0) frames.push({ id, event, data: data.join('\n') });
  }
  return { frames, rest };
}

export type FollowState = 'connecting' | 'open' | 'reconnecting' | 'ended';

export interface FollowDeps {
  fetch: (url: string, init: RequestInit) => Promise<Response>;
  withAuth: (init: RequestInit) => Promise<RequestInit>;
  apiUrl: () => string;
  /** Waits `ms`, or less when `signal` aborts. */
  sleep: (ms: number, signal: AbortSignal) => Promise<void>;
}

export const FIRST_RETRY_MS = 1_000;
export const MAX_RETRY_MS = 30_000;

/** The wait before the next try, after `failures` tries in a row that got no event. */
export function retryDelay(failures: number): number {
  return Math.min(MAX_RETRY_MS, FIRST_RETRY_MS * 2 ** Math.max(0, failures - 1));
}

function abortableSleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) return resolve();
    const timer = setTimeout(done, ms);
    function done() {
      clearTimeout(timer);
      signal.removeEventListener('abort', done);
      resolve();
    }
    signal.addEventListener('abort', done);
  });
}

const DEFAULT_DEPS: FollowDeps = {
  fetch: (url, init) => fetch(url, init),
  withAuth,
  apiUrl: getApiUrl,
  sleep: abortableSleep,
};

/** The last event of a session that ends: the `status` event of `closed` or `failed`. */
export function isFinalEvent(event: SessionEvent): boolean {
  if (event.kind !== 'status') return false;
  const state = event.data.state;
  return state === 'closed' || state === 'failed';
}

/** A refusal that a new try does not change: the session is not visible, or not the caller's. */
function isFinal(error: unknown): boolean {
  return error instanceof AgentSessionApiError && (error.kind === 'not_found' || error.kind === 'forbidden' || error.kind === 'invalid');
}

/**
 * `read` until it gives a value. A refusal that a new try does not change (404, 403, 422)
 * rejects; any other failure (a 5xx, the network) waits as the stream does (`retryDelay`)
 * and tries again, after `onRetry`. Resolves undefined when `signal` aborts.
 */
export async function readWithRetry<T>(
  read: (signal: AbortSignal) => Promise<T>,
  {
    signal,
    onRetry,
    sleep = abortableSleep,
  }: { signal: AbortSignal; onRetry?: (failures: number) => void; sleep?: FollowDeps['sleep'] },
): Promise<T | undefined> {
  let failures = 0;
  while (!signal.aborted) {
    try {
      return await read(signal);
    } catch (error) {
      if (signal.aborted) break;
      if (isFinal(error)) throw error;
      failures += 1;
      onRetry?.(failures);
      await sleep(retryDelay(failures), signal);
    }
  }
  return undefined;
}

/** The message of a stream that ended for good (a work run's events, once the run is not live). */
export const END_EVENT = 'end';

/**
 * Follow the events after `afterSeq` until `signal` aborts, or until the last event of a
 * closed (or failed) session, or an `end` message. Each event goes to `onEvent` once, in `seq`
 * order. Resolves when it ends; rejects with an `AgentSessionApiError` on a 404 or a 403 (no
 * new try).
 *
 * `path`: another stream of the same events, under the API's host (a work run's events,
 * which a person who does not own the session may read); the session's own by default.
 */
export async function followSession({
  sessionId,
  path,
  afterSeq = 0,
  signal,
  onEvent,
  onState,
  deps = DEFAULT_DEPS,
}: {
  sessionId: string;
  path?: string;
  afterSeq?: number;
  signal: AbortSignal;
  onEvent: (event: SessionEvent) => void;
  onState?: (state: FollowState) => void;
  deps?: FollowDeps;
}): Promise<void> {
  const base = path ?? `${AGENT_SESSIONS_API}/${encodeURIComponent(sessionId)}/stream`;
  const joiner = base.includes('?') ? '&' : '?';
  let lastSeq = afterSeq;
  let failures = 0;
  let ended = false;
  while (!signal.aborted && !ended) {
    onState?.(failures === 0 ? 'connecting' : 'reconnecting');
    let gotEvent = false;
    try {
      const headers: Record<string, string> = { Accept: 'text/event-stream' };
      if (lastSeq > 0) headers['Last-Event-ID'] = String(lastSeq);
      const url = `${deps.apiUrl()}${base}${joiner}after_seq=${lastSeq}`;
      const res = await deps.fetch(url, await deps.withAuth({ headers, signal, cache: 'no-store' }));
      if (!res.ok || !res.body) {
        const body = await res.json().catch(() => null);
        throw errorFromBody(res.status, body);
      }
      onState?.('open');
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let finished = false;
      let buffer = '';
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const { frames, rest } = parseSseFrames(buffer);
          buffer = rest;
          for (const frame of frames) {
            if (frame.event === END_EVENT) {
              finished = true;
              break;
            }
            let event: SessionEvent;
            try {
              event = JSON.parse(frame.data) as SessionEvent;
            } catch {
              continue; // not an event: never stop the page for it
            }
            if (typeof event.seq !== 'number' || event.seq <= lastSeq) continue;
            lastSeq = event.seq;
            gotEvent = true;
            onEvent(event);
            if (isFinalEvent(event)) ended = true;
          }
          if (finished) break;
        }
      } finally {
        // The server sends nothing after `end`: let the connection go.
        if (finished) void Promise.resolve(reader.cancel?.()).catch(() => undefined);
        reader.releaseLock?.();
      }
      if (finished) ended = true;
    } catch (error) {
      if (signal.aborted) break;
      if (isFinal(error)) {
        onState?.('ended');
        throw error;
      }
    }
    if (ended || signal.aborted) break;
    failures = gotEvent ? 1 : failures + 1;
    onState?.('reconnecting');
    await deps.sleep(retryDelay(failures), signal);
  }
  onState?.('ended');
}
