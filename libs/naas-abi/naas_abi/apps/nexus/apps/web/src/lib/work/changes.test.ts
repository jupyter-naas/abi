import { describe, expect, it, vi } from 'vitest';

import {
  FIRST_RETRY_MS,
  MAX_RETRY_MS,
  STEADY_MS,
  followChanges,
  readChange,
  readsOf,
  retryDelay,
  type ChangesDeps,
  type ChangesState,
  type SyncReason,
} from './changes';
import { WorkApiError } from './api';
import type { BoardChange } from './types';

const encoder = new TextEncoder();

/** A 200 whose body gives `chunks`, then ends (or stays open with `hold`). */
function stream(chunks: string[], hold?: AbortSignal): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      if (!hold) {
        controller.close();
        return;
      }
      hold.addEventListener('abort', () => controller.error(new DOMException('Aborted', 'AbortError')));
    },
  });
  return new Response(body, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}

function refused(status: number, detail: unknown = 'no'): Response {
  return new Response(JSON.stringify({ detail }), { status, headers: { 'Content-Type': 'application/json' } });
}

const change = (data: object) => `event: work.changed\ndata: ${JSON.stringify(data)}\n\n`;

function harness(
  answers: ((signal: AbortSignal) => Response | Promise<Response>)[],
  now: () => number = () => 0,
) {
  const controller = new AbortController();
  const urls: string[] = [];
  const sleeps: number[] = [];
  const events: string[] = [];
  const changes: BoardChange[] = [];
  const states: ChangesState[] = [];
  let call = 0;
  const deps: ChangesDeps = {
    fetch: vi.fn(async (url: string, init: RequestInit) => {
      urls.push(url);
      expect(new Headers(init.headers).get('Authorization')).toBe('Bearer t');
      const answer = answers[Math.min(call++, answers.length - 1)];
      return answer(init.signal as AbortSignal);
    }),
    withAuth: async (init) => ({ ...init, headers: { ...(init.headers as Record<string, string>), Authorization: 'Bearer t' } }),
    apiUrl: () => 'https://api.example',
    sleep: async (ms) => {
      sleeps.push(ms);
    },
    now,
  };
  const run = () =>
    followChanges({
      workspaceId: 'ws 1',
      signal: controller.signal,
      deps,
      onChange: (c) => {
        changes.push(c);
        events.push(`change:${c.project}`);
      },
      onSync: (reason: SyncReason) => events.push(`sync:${reason}`),
      onState: (state) => states.push(state),
    });
  return { controller, urls, sleeps, events, changes, states, run, calls: () => call };
}

describe('retryDelay', () => {
  it('waits 1 s, then twice as long after each failure, up to 30 s', () => {
    expect([1, 2, 3, 4, 5, 6, 7, 20].map(retryDelay)).toEqual([1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
    expect(retryDelay(0)).toBe(FIRST_RETRY_MS);
    expect(retryDelay(100)).toBe(MAX_RETRY_MS);
  });
});

describe('readChange', () => {
  it('reads a change', () => {
    expect(
      readChange(JSON.stringify({ workspace: 'ws', project: 4, documents: [{ collection: 'task_cards', id: '7', version: 3 }] })),
    ).toEqual({ workspace: 'ws', project: 4, documents: [{ collection: 'task_cards', id: '7', version: 3 }] });
    expect(readChange(JSON.stringify({ workspace: 'ws', project: null, documents: [], all: true }))).toEqual({
      workspace: 'ws',
      project: null,
      documents: [],
      all: true,
    });
  });

  it('keeps the organisation of a change of a person in it', () => {
    expect(
      readChange(
        JSON.stringify({
          workspace: 'ws',
          project: null,
          organisation: 'org-1',
          documents: [{ collection: 'master_sessions', id: 'person:org-1:usr_1', version: 2 }],
        }),
      ),
    ).toEqual({
      workspace: 'ws',
      project: null,
      organisation: 'org-1',
      documents: [{ collection: 'master_sessions', id: 'person:org-1:usr_1', version: 2 }],
    });
    expect(readChange(JSON.stringify({ workspace: 'ws', project: null, organisation: 4, documents: [] }))).toEqual({
      workspace: 'ws',
      project: null,
      documents: [],
    });
  });

  it('gives null for anything else, and drops a bad document', () => {
    expect(readChange('not json')).toBeNull();
    expect(readChange('null')).toBeNull();
    expect(readChange(JSON.stringify({ project: 1, documents: [] }))).toBeNull();
    expect(readChange(JSON.stringify({ workspace: 'ws', documents: 'x' }))).toBeNull();
    expect(
      readChange(JSON.stringify({ workspace: 'ws', project: '4', documents: [null, { collection: 'runs' }, { collection: 'runs', id: 'r' }] })),
    ).toEqual({ workspace: 'ws', project: null, documents: [{ collection: 'runs', id: 'r' }] });
  });
});

describe('readsOf', () => {
  const of = (documents: BoardChange['documents'], project: number | null = 4, all = false) =>
    readsOf({ workspace: 'ws', project, documents, ...(all ? { all } : {}) });

  it('names the tasks, with the card version and its deletion', () => {
    const reads = of([
      { collection: 'task_bodies', id: '7' },
      { collection: 'task_cards', id: '7', version: 5 },
      { collection: 'task_events', id: '7:12' },
      { collection: 'task_cards', id: '9', deleted: true },
    ]);
    expect([...reads.tasks]).toEqual([
      [7, { version: 5, deleted: false }],
      [9, { version: null, deleted: true }],
    ]);
    expect(reads).toMatchObject({ projects: false, workflows: false, project: null });
  });

  it('skips a run of its own id, a bad id and a task of no project', () => {
    expect(of([{ collection: 'runs', id: 'abc' }]).tasks.size).toBe(0);
    expect(of([{ collection: 'runs', id: '7:abc' }]).tasks.has(7)).toBe(true);
    expect(of([{ collection: 'task_cards', id: '07' }]).tasks.size).toBe(0);
    expect(of([{ collection: 'task_cards', id: '7' }], null).tasks.size).toBe(0);
  });

  it('names the schedules by the id after the project, with the project of each document', () => {
    const reads = of([
      { collection: 'schedules', id: '4:12', version: 3 },
      { collection: 'schedules', id: '4:15', deleted: true },
      { collection: 'schedules', id: '4:x' },
      { collection: 'schedules', id: '15' },
    ]);
    expect([...reads.schedules]).toEqual([
      [12, [{ project: 4, deleted: false }]],
      [15, [{ project: 4, deleted: true }]],
    ]);
    expect(reads.tasks.size).toBe(0);
  });

  it("keeps both documents of a move: the new project's, then the old one's delete", () => {
    const reads = of([
      { collection: 'schedules', id: '5:12', version: 1 },
      { collection: 'schedules', id: '4:12', deleted: true },
    ]);
    expect(reads.schedules.get(12)).toEqual([
      { project: 5, deleted: false },
      { project: 4, deleted: true },
    ]);
  });

  it('asks for the projects, the workflows, or the whole project', () => {
    expect(of([{ collection: 'projects', id: '4' }], null).projects).toBe(true);
    expect(of([{ collection: 'workspace_workflows', id: 'ws' }], null).workflows).toBe(true);
    expect(of([], 4, true).project).toBe(4);
  });
});

describe('followChanges', () => {
  it('reads the board on connect, passes each change and reset, and skips comments', async () => {
    const h = harness([
      () =>
        stream([
          ': keep-alive\n\n',
          change({ workspace: 'ws 1', project: 2, documents: [{ collection: 'task_cards', id: '1', version: 2 }] }),
          'event: other\ndata: {}\n\n',
          'event: work.changed\ndata: not json\n\n',
          'event: reset\ndata: {"workspace": "ws 1"}\n\n',
          'event: work.cha',
          'nged\ndata: {"workspace":"ws 1","project":3,"documents":[]}\n\n',
        ]),
      (signal) => stream([], signal),
    ]);
    const done = h.run();
    await vi.waitFor(() => expect(h.calls()).toBe(2));
    h.controller.abort();
    await done;
    expect(h.urls[0]).toBe('https://api.example/api/work/workspaces/ws%201/changes');
    expect(h.events).toEqual(['sync:connect', 'change:2', 'sync:reset', 'change:3', 'sync:connect']);
  });

  it('reads the board again after each reconnect, after a 1 s wait', async () => {
    // Each stream stays open STEADY_MS: each end is a good try.
    let clock = 0;
    const h = harness([() => stream([]), () => stream([]), (signal) => stream([], signal)], () => (clock += STEADY_MS));
    const done = h.run();
    await vi.waitFor(() => expect(h.calls()).toBe(3));
    h.controller.abort();
    await done;
    expect(h.events).toEqual(['sync:connect', 'sync:connect', 'sync:connect']);
    // The end of a steady stream: the wait starts again at 1 s.
    expect(h.sleeps).toEqual([1000, 1000]);
    expect(h.states.slice(0, 4)).toEqual(['connecting', 'open', 'reconnecting', 'reconnecting']);
  });

  it('backs off on failures, and resets after an open', async () => {
    const h = harness([
      () => refused(500),
      () => refused(503, { code: 'UNAVAILABLE', message: 'down' }),
      () => {
        throw new TypeError('Failed to fetch');
      },
      () => refused(429),
      () => stream([change({ workspace: 'ws 1', project: 1, documents: [] })]),
      (signal) => stream([], signal),
    ]);
    const done = h.run();
    await vi.waitFor(() => expect(h.calls()).toBe(6));
    h.controller.abort();
    await done;
    // The fifth try gave a message: a good try, the wait starts again at 1 s.
    expect(h.sleeps).toEqual([1000, 2000, 4000, 8000, 1000]);
    expect(h.events).toEqual(['sync:connect', 'change:1', 'sync:connect']);
  });

  it('counts a 200 that closes at once as a failure, so the waits grow', async () => {
    const h = harness([() => stream([]), () => stream([]), () => stream([': open\n\n']), (signal) => stream([], signal)]);
    const done = h.run();
    await vi.waitFor(() => expect(h.calls()).toBe(4));
    h.controller.abort();
    await done;
    // Each open still reads the board again, but never once a second for ever.
    expect(h.sleeps).toEqual([1000, 2000, 4000]);
    expect(h.events).toEqual(['sync:connect', 'sync:connect', 'sync:connect', 'sync:connect']);
  });

  it('stops on a 404 or a 403', async () => {
    for (const status of [404, 403]) {
      const h = harness([() => refused(status)]);
      const error = await h.run().catch((e: unknown) => e);
      expect(error).toBeInstanceOf(WorkApiError);
      expect(h.calls()).toBe(1);
      expect(h.sleeps).toEqual([]);
      expect(h.states.at(-1)).toBe('ended');
    }
  });

  it('stops when aborted, without a new try', async () => {
    const h = harness([(signal) => stream([change({ workspace: 'ws 1', project: 1, documents: [] })], signal)]);
    const done = h.run();
    await vi.waitFor(() => expect(h.events).toEqual(['sync:connect', 'change:1']));
    h.controller.abort();
    await expect(done).resolves.toBeUndefined();
    expect(h.calls()).toBe(1);
    expect(h.sleeps).toEqual([]);
    expect(h.states.at(-1)).toBe('ended');
  });
});
