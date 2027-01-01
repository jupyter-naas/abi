// @vitest-environment jsdom
import { act, createElement, useState, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession, SessionPage } from '@/lib/agent-sessions/types';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/navigation', () => ({ usePathname: () => '/workspace/w1/agent-sessions' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));

import { AgentSessionsSection } from '@/components/shell/sidebar/agent-sessions-section';
import {
  WorkspaceAgentSessionsProvider,
  useAgentSessionsList,
  type WorkspaceAgentSessions,
} from './workspace-agent-sessions';

function session(id: string, workspace_id = 'w1'): AgentSession {
  const at = '2026-12-07T10:00:00+00:00';
  return {
    id,
    owner: 'u1',
    workspace_id,
    profile_id: 'fake',
    title: id,
    state: 'idle',
    mode: null,
    agent: null,
    current_turn_id: null,
    open_requests: [],
    last_seq: 0,
    created_at: at,
    updated_at: at,
    last_activity_at: at,
    machine_id: null,
    direct: false,
    environment_id: null,
    repository: null,
    branch: null,
  };
}

type ListParams = Parameters<AgentSessionsApi['list']>[0];

function fakeApi(list: (params: ListParams) => Promise<SessionPage>) {
  const calls: ListParams[] = [];
  const api = {
    list: vi.fn(async (params: ListParams) => {
      calls.push(params);
      return list(params);
    }),
    profiles: vi.fn(async () => ({ items: [] })),
  } as unknown as AgentSessionsApi;
  return { api, calls, pageReads: () => calls.filter((c) => c.cursor) };
}

/** An observer that sees its node at once, as when "Show more" is on screen. */
class VisibleObserver {
  static made = 0;
  constructor(private readonly callback: IntersectionObserverCallback) {
    VisibleObserver.made += 1;
  }
  observe(node: Element) {
    queueMicrotask(() =>
      this.callback([{ isIntersecting: true, target: node } as IntersectionObserverEntry], this as unknown as IntersectionObserver),
    );
  }
  disconnect() {}
  unobserve() {}
  takeRecords() {
    return [];
  }
}

let mounted: Mounted | null = null;
beforeEach(() => {
  VisibleObserver.made = 0;
  vi.stubGlobal('IntersectionObserver', VisibleObserver);
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

async function settle(times = 5) {
  for (let i = 0; i < times; i += 1) await mounted!.flush();
}

describe('AgentSessionsSection: more pages', () => {
  it('does not read a page again with no click after its read failed', async () => {
    let failNext = true;
    const { api, pageReads } = fakeApi(async (params) => {
      if (params.state === 'waiting') return { items: [], cursor: null };
      if (!params.cursor) return { items: [session('a1')], cursor: 'c1' };
      // A read takes time, as on a network: the page renders while it runs.
      await new Promise((resolve) => setTimeout(resolve, 5));
      if (failNext) throw new Error('The sessions could not be read');
      return { items: [session('a2')], cursor: null };
    });
    mounted = await mount(
      ({ api: given }: { api: AgentSessionsApi }) =>
        createElement(WorkspaceAgentSessionsProvider, { workspaceId: 'w1', enabled: true, api: given }, createElement(AgentSessionsSection)),
      { api },
    );
    await act(async () => new Promise((resolve) => setTimeout(resolve, 50)));
    await settle(10);

    // The sentinel is on screen: one read, which fails; no read after it.
    expect(pageReads()).toHaveLength(1);
    expect(pageReads()[0].cursor).toBe('c1');
    await act(async () => new Promise((resolve) => setTimeout(resolve, 50)));
    await settle(10);
    expect(pageReads()).toHaveLength(1);
    expect(mounted.host.textContent).toContain('The sessions could not be read');

    // The person asks again: the read goes, and the next page comes.
    failNext = false;
    const more = [...mounted.host.querySelectorAll('button')].find((b) => b.textContent?.includes('Show more'))!;
    await mounted.click(more);
    await settle(5);
    expect(pageReads()).toHaveLength(2);
    expect([...mounted.host.querySelectorAll('[data-session-id]')].map((n) => n.getAttribute('data-session-id'))).toEqual(['a1', 'a2']);
    expect(mounted.host.textContent).not.toContain('Show more');
  });
});

describe('WorkspaceAgentSessionsProvider: another workspace', () => {
  it('drops the page read for the last workspace', async () => {
    let resolveA: (page: SessionPage) => void = () => undefined;
    let signalA: AbortSignal | undefined;
    const { api } = fakeApi((params) => {
      if (params.state === 'waiting') return Promise.resolve({ items: [], cursor: null });
      if (params.workspaceId === 'A' && !params.cursor) return Promise.resolve({ items: [session('a1', 'A')], cursor: 'ca' });
      if (params.workspaceId === 'A') {
        signalA = params.signal;
        return new Promise<SessionPage>((resolve) => {
          resolveA = resolve;
        });
      }
      return Promise.resolve({ items: [session('b1', 'B')], cursor: null });
    });

    let shared: WorkspaceAgentSessions | null = null;
    let setWorkspace: (id: string) => void = () => undefined;
    function Probe() {
      shared = useAgentSessionsList();
      return null;
    }
    function Harness() {
      const [workspaceId, set] = useState('A');
      setWorkspace = set;
      return createElement(WorkspaceAgentSessionsProvider, { workspaceId, enabled: true, api }, createElement(Probe));
    }
    vi.stubGlobal('IntersectionObserver', undefined);
    mounted = await mount(Harness, {});
    await settle();
    expect(shared!.sessions!.map((s) => s.id)).toEqual(['a1']);

    await act(async () => shared!.loadMore());
    expect(signalA).toBeDefined();
    await act(async () => setWorkspace('B'));
    await settle();
    expect(signalA!.aborted).toBe(true);

    // The answer for A comes late: B's list and cursor stay B's.
    await act(async () => resolveA({ items: [session('a2', 'A')], cursor: 'ca2' }));
    await settle();
    expect(shared!.workspaceId).toBe('B');
    expect(shared!.sessions!.map((s) => s.id)).toEqual(['b1']);
    expect(shared!.hasMore).toBe(false);
    expect(shared!.loadingMore).toBe(false);
  });
});

describe('WorkspaceAgentSessionsProvider: the person', () => {
  let shared: WorkspaceAgentSessions | null = null;
  const ids = () => shared!.sessions!.map((each) => each.id);
  async function open(own: AgentSession[]) {
    const { api } = fakeApi(async (params) => ({ items: params.state ? [] : own, cursor: null }));
    function Probe() {
      shared = useAgentSessionsList();
      return null;
    }
    mounted = await mount(({ api: given }: { api: AgentSessionsApi }) => createElement(WorkspaceAgentSessionsProvider, { workspaceId: 'w1', enabled: true, api: given }, createElement(Probe)), { api });
    await settle();
  }

  it('is the owner of the sessions in the list', async () => {
    await open([session('a1')]);
    expect(shared!.me).toBe('u1');
  });

  it('is not known with no session', async () => {
    await open([]);
    expect(shared!.me).toBeNull();
  });

  it.each([['some', [session('a1')]], ['no', []]])('does not get the session of another person in a list with %s sessions', async (_, own) => {
    await open(own);
    const before = ids();
    await act(async () => shared!.noteSession({ ...session('b1'), owner: 'u2' }));
    await settle();
    expect(ids()).toEqual(before);
  });

  it('gets a session of their own at once, and its first one with the next read', async () => {
    const own = [session('a1')];
    await open(own);
    const note = shared!.noteSession;
    await act(async () => note(session('a2')));
    expect(ids().sort()).toEqual(['a1', 'a2']);
    await mounted!.unmount();

    const first: AgentSession[] = [];
    await open(first);
    first.push(session('a3'));
    await act(async () => shared!.noteSession(first[0]));
    await settle();
    expect(ids()).toEqual(['a3']);
  });
});
