// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSettings } from '@/lib/agent-sessions/types';
import type { Coordinator, CoordinatorsApi, MasterState } from '@/lib/work/coordinators';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));

import { CoordinatorList } from './coordinator-list';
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
      return { id, owner: 'me', settings: SETTINGS };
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
    mounted = await mount(CoordinatorList, {
      workspaceId: 'ws',
      api: {} as CoordinatorsApi,
      sessionsApi: sessionsApi(),
      coordinators: [
        coordinator('project:1', { session_id: 'session-mine', live: true, inherits: true }),
        coordinator('project:2', { session_id: 'session-other' }),
        coordinator('project:3', {}),
      ],
      profiles,
      providers: { claude: 'coordinator' },
      projectNames: new Map<number, string>(),
      openKey: null,
      onOpen: vi.fn(),
      onChanged: vi.fn(),
    });
    await mounted.flush();
    const meta = (key: string) =>
      mounted!.host.querySelector(`[data-testid="coordinator-${key}"] .work-coordinators-meta`)?.textContent;
    expect(meta('project:1')).toBe(`Project · ${REAL} · Default`);
    expect(meta('project:2')).toBe('Project · Coordinator · asked for Sonnet 5 · asked for Max');
    // No session yet: the recipe that its first start uses.
    expect(meta('project:3')).toBe('Project · Coordinator · anthropic/claude-sonnet-5 · max');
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
    expect(mounted.host.querySelector('[data-testid="agent-settings-line"]')?.textContent).toBe(REAL);
  });
});
