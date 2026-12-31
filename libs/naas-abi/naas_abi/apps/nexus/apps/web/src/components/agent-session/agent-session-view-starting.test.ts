// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));
const stream = vi.hoisted(() => ({ events: [] as { state: string; at: string }[] }));
vi.mock('@/lib/agent-sessions/stream', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/agent-sessions/stream')>()),
  followSession: vi.fn(async (args: { onEvent: (event: unknown) => void }) => {
    stream.events.forEach(({ state, at }, i) =>
      args.onEvent({ session_id: 's1', seq: i + 1, at, kind: 'status', turn_id: null, data: { state } }),
    );
  }),
}));

import { AgentSessionView } from './agent-session-view';

const NOW = Date.parse('2026-12-01T12:00:30Z');
let mounted: Mounted | null = null;
beforeEach(() => vi.spyOn(Date, 'now').mockReturnValue(NOW));
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

/** The session was made two hours before, with no first prompt. */
async function show(events: { state: string; at: string }[], lastSeq = events.length, own: object = {}) {
  stream.events = events;
  const session = {
    id: 's1', workspace_id: 'w1', profile_id: 'p', title: 'S', state: 'starting', repository: 'acme/app', branch: 'x',
    created_at: '2026-12-01T10:00:00Z', last_seq: lastSeq, machine_id: null, direct: false, open_requests: [], ...own,
  };
  const api = {
    get: vi.fn(async () => session),
    profiles: vi.fn(async () => ({ items: [] })),
    repos: vi.fn(async () => []),
    branches: vi.fn(async () => []),
    pulls: vi.fn(async () => []),
  } as unknown as AgentSessionsApi;
  mounted = await mount(AgentSessionView, { sessionId: 's1', api });
  await mounted.flush();
  return mounted.host.querySelector('[data-testid="agent-session-starting"]')?.textContent ?? null;
}

describe('AgentSessionView while the agent starts', () => {
  it('shows each step of the first start, from its status', async () => {
    const text = await show([{ state: 'starting', at: '2026-12-01T12:00:00Z' }]);
    expect(text).toContain('A sandbox of its own is made');
    expect(text).toContain('The repository is cloned');
    expect(text).toContain('30 seconds so far');
  });

  it('counts a later start from its own status, with no sandbox and no clone', async () => {
    const text = await show([
      { state: 'starting', at: '2026-12-01T10:00:00Z' },
      { state: 'idle', at: '2026-12-01T10:00:20Z' },
      { state: 'taken_over', at: '2026-12-01T11:00:00Z' },
      { state: 'starting', at: '2026-12-01T12:00:20Z' },
    ]);
    expect(text).toContain('10 seconds so far');
    expect(text).toContain('starts again in the sandbox of this session');
    expect(text).not.toContain('cloned');
    expect(text).not.toContain('longer than usual');
  });

  it('is still the first start when it is written again before the agent was up', async () => {
    const text = await show([
      { state: 'starting', at: '2026-12-01T12:00:00Z' },
      { state: 'starting', at: '2026-12-01T12:00:25Z' },
    ]);
    expect(text).toContain('The repository is cloned');
    expect(text).toContain('5 seconds so far');
  });

  it('names no sandbox for a session that runs directly on a machine', async () => {
    const text = await show([{ state: 'starting', at: '2026-12-01T12:00:00Z' }], 1, { direct: true, machine_id: 'm1', repository: null });
    expect(text).toContain('The agent starts on your machine');
    expect(text).not.toContain('sandbox');
  });

  it('says no step before the events of an older session are read', async () => {
    expect(await show([], 9)).toBeNull();
    await mounted!.unmount();
    expect(await show([], 0)).toContain('A sandbox of its own is made');
  });
});
