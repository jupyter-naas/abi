// @vitest-environment jsdom
import { act, createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createRoot, type Root } from 'react-dom/client';
import { AgentSessionApiError, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { READ_AGAIN_MS, useReadSessions } from './use-read-sessions';

let root: Root;
const get = vi.fn();
const api = { get } as unknown as AgentSessionsApi;

function Probe({ ids, live }: { ids: string[]; live: string[] }) {
  const read = useReadSessions(api, ids, live);
  return createElement('p', null, ids.map((id) => `${id}:${read.get(id)?.title ?? read.get(id)}`).join(' '));
}
const render = (ids: string[], live: string[]) => act(async () => root.render(createElement(Probe, { ids, live })));
const pass = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  let reads = 0;
  get.mockReset();
  get.mockImplementation(async (id: string) => {
    if (id === 'other') throw new AgentSessionApiError('not_found', 404, 'not found');
    reads += 1;
    return { id, title: `read ${reads}` };
  });
  const host = document.createElement('div');
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  document.body.innerHTML = '';
  vi.useRealTimers();
});

describe('useReadSessions', () => {
  it('reads each session once, and a live one again until it ends', async () => {
    await render(['ended', 'live', 'other'], ['live', 'other']);
    expect(document.body.textContent).toBe('ended:read 1 live:read 2 other:null');
    await pass(READ_AGAIN_MS);
    // Neither the ended one nor the refused one is read again.
    expect(get.mock.calls.map(([id]) => id)).toEqual(['ended', 'live', 'other', 'live']);
    await render(['ended', 'live', 'other'], []);
    expect(document.body.textContent).toBe('ended:read 1 live:read 4 other:null');
    await pass(READ_AGAIN_MS * 3);
    expect(get).toHaveBeenCalledTimes(5);
  });

  it('keeps what it read when a later read fails', async () => {
    await render(['live'], ['live']);
    for (const error of [new Error('restarting'), new AgentSessionApiError('forbidden', 403, 'no')]) {
      get.mockRejectedValueOnce(error);
      await pass(READ_AGAIN_MS);
      expect(document.body.textContent).toBe('live:read 1');
    }
    await pass(READ_AGAIN_MS);
    expect(document.body.textContent).toBe('live:read 2');
  });

  it('reads again after an error, never after a refusal', async () => {
    get.mockRejectedValueOnce(new AgentSessionApiError('unavailable', 502, 'bad gateway'));
    get.mockRejectedValueOnce(new TypeError('network'));
    await render(['live', 'ended', 'other'], ['live', 'other']);
    expect(document.body.textContent).toBe('live:undefined ended:undefined other:null');
    // Another change of the page does not hurry it.
    await render(['live', 'ended', 'other'], ['live']);
    expect(get).toHaveBeenCalledTimes(3);
    await pass(READ_AGAIN_MS);
    expect(document.body.textContent).toBe('live:read 2 ended:read 1 other:null');
    await pass(READ_AGAIN_MS);
    expect(get.mock.calls.map(([id]) => id).slice(3)).toEqual(['ended', 'live', 'live']);
  });

  it('ends the last read of a session when another one ends meanwhile', async () => {
    await render(['a', 'b'], ['a', 'b']);
    const answers: Array<() => void> = [];
    get.mockImplementation(
      (id: string, signal: AbortSignal) =>
        new Promise((resolve, reject) => {
          signal.addEventListener('abort', () => reject(new Error('aborted')));
          answers.push(() => resolve({ id, title: 'last' }));
        }),
    );
    await render(['a', 'b'], ['b']);
    await render(['a', 'b'], []);
    await act(async () => answers.forEach((answer) => answer()));
    expect(document.body.textContent).toBe('a:last b:last');
  });
});
