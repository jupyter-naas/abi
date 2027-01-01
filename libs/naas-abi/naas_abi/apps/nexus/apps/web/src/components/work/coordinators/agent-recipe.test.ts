// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession, AgentSettings } from '@/lib/agent-sessions/types';
import type { Coordinator, CoordinatorsApi, MasterState } from '@/lib/work/coordinators';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));

import { CoordinatorChat } from './coordinator-chat';
import { MasterPanel } from './master-panel';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const SETTINGS: AgentSettings = {
  program: 'Claude Code',
  model: { asked: 'anthropic/claude-sonnet-5', value: 'claude-sonnet-5-5', source: 'used', refused: false },
  effort: { asked: 'max', value: 'high', source: 'option', refused: true },
};
const REAL = 'Claude Code · Sonnet 5.5 (asked for Sonnet 5) · High (Max was refused)';
const profiles = [{ id: 'coordinator', name: 'Coordinator', models: [], efforts: [] }];
const sessionsApi = () =>
  ({
    get: vi.fn(async (id: string) => {
      if (id !== 'session-mine') throw new Error('not found');
      return { id, owner: 'me', state: 'idle', open_requests: [], settings: SETTINGS };
    }),
  }) as unknown as AgentSessionsApi;

const coordinator = (key: string, more: Partial<Coordinator>): Coordinator => ({
  key,
  kind: 'project',
  label: key,
  enabled: true,
  recipe: { provider: 'claude', model: 'anthropic/claude-sonnet-5', effort: 'max' },
  inherits: false,
  live: false,
  starting: false,
  session_id: null,
  resumes: false,
  queued: 0,
  error: null,
  unread: 0,
  escalations: 0,
  open_items: 0,
  proposals: 0,
  requests: 0,
  workspace_id: 'ws',
  project_id: 1,
  ...more,
});

describe('what a coordinator and a Master work with', () => {
  it("shows a coordinator's session's values, else what its recipe asks for", async () => {
    const mine = { id: 'session-mine', state: 'idle', open_requests: [], settings: SETTINGS } as unknown as AgentSession;
    const line = async (one: Coordinator) => {
      await mounted?.unmount();
      mounted = await mount(CoordinatorChat, {
        workspaceId: 'ws',
        api: { threads: async () => ({ items: [] }), log: async () => ({ entries: [], more: false, read_up_to: 0, unread: 0 }) } as unknown as CoordinatorsApi,
        sessionsApi: sessionsApi(),
        coordinator: one,
        requests: [],
        sessions: new Map([['session-mine', mine], ['session-other', null]]),
        profiles,
        providers: { claude: 'coordinator' },
        projectNames: new Map<number, string>(),
        threadId: null,
        turn: 0,
        requestsHref: '',
        power: { busy: null, turn: vi.fn(), dialog: null },
        onBack: vi.fn(),
        onThread: vi.fn(),
        onChanged: vi.fn(),
        onSettled: vi.fn(),
      });
      await mounted.flush();
      return mounted.host.querySelector('.work-coordinators-agent')?.textContent;
    };
    expect(await line(coordinator('project:1', { session_id: 'session-mine', live: true, inherits: true }))).toBe(REAL);
    expect(await line(coordinator('project:2', { session_id: 'session-other' }))).toBe('Coordinator · asked for Sonnet 5 · asked for Max');
    // No session yet: the recipe that its first start uses.
    expect(await line(coordinator('project:3', {}))).toBe('Coordinator · anthropic/claude-sonnet-5 · max');
  });

  it("shows the Master's session's values", async () => {
    const master: MasterState = {
      live: true,
      starting: false,
      session_id: 'session-mine',
      project_id: null,
      provider: 'master',
      model: null,
      effort: 'max',
      resumes: false,
      error: null,
    };
    mounted = await mount(MasterPanel, {
      workspaceId: 'ws',
      api: {} as CoordinatorsApi,
      sessionsApi: sessionsApi(),
      master,
      error: null,
      requests: [],
      focus: null,
      profiles,
      projectNames: new Map<number, string>(),
      onMaster: vi.fn(),
      onAnswered: vi.fn(),
    });
    await mounted.flush();
    const facts = [...mounted.host.querySelectorAll('[data-testid="master-facts"] dd')].map((each) => each.textContent);
    expect(facts).toEqual(['Claude Code', 'Sonnet 5.5 (asked for Sonnet 5)', 'High (Max was refused)']);
  });
});
