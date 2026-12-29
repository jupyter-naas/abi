// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { CoordinatorsApi, MasterRequest } from '@/lib/work/coordinators';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));

import { MasterPanel } from './master-panel';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

function request(overrides: Partial<MasterRequest> = {}): MasterRequest {
  return {
    id: 7,
    person: 'usr_mia',
    master: "web's coordinator's Master",
    action: { kind: 'api', method: 'POST', path: '/api/work/tasks/4/move', body: { stage: 'done' } },
    why: 'It passed QA.',
    created_at: '2026-12-15T10:00:00Z',
    expires_at: '2026-12-15T10:30:00Z',
    state: 'pending',
    comment: null,
    decided_at: null,
    decided_by: null,
    finished_at: null,
    status: null,
    code: null,
    error: null,
    has_output: false,
    needs: ['approve:done'],
    yours: false,
    may_approve: true,
    may_decline: true,
    ...overrides,
  };
}

function props(requests: MasterRequest[], api: Partial<CoordinatorsApi> = {}) {
  return {
    workspaceId: 'ws-1',
    api: api as CoordinatorsApi,
    sessionsApi: {} as AgentSessionsApi,
    master: 'none' as const,
    error: null,
    requests,
    focus: 7,
    profiles: [],
    projectNames: new Map<number, string>(),
    onMaster: vi.fn(),
    onAnswered: vi.fn(),
  };
}

describe('MasterPanel: a person with no Master of their own', () => {
  it("says why, and still shows a coordinator's Master's request they may approve", async () => {
    const approveMaster = vi.fn(async () => request({ state: 'approved' }));
    const onAnswered = vi.fn();
    mounted = await mount(MasterPanel, { ...props([request()], { approveMaster }), onAnswered });

    expect(mounted.host.textContent).toContain('You have no Master through this Business workspace');
    const row = mounted.host.querySelector('[data-testid="master-request-7"]');
    expect(row?.textContent).toContain("web's coordinator's Master");
    expect(row?.textContent).toContain('needs approve:done');
    expect(row?.textContent).toContain('Master of another person');
    expect(row?.textContent).not.toContain('usr_mia');
    expect(mounted.host.querySelector('[data-testid="master-start"]')).toBeNull();

    await mounted.click(row?.querySelector('[data-testid="master-request-approve"]') ?? null);
    await mounted.flush();
    expect(approveMaster).toHaveBeenCalledWith('ws-1', 7, undefined);
    expect(onAnswered).toHaveBeenCalled();
  });

  it("names the Master's person by their name, never by their id", async () => {
    mounted = await mount(MasterPanel, props([request({ person_name: 'Mia Lane' })]));
    const row = mounted.host.querySelector('[data-testid="master-request-7"]');
    expect(row?.textContent).toContain('Master of Mia Lane');
    expect(row?.textContent).not.toContain('usr_mia');
  });

  it('shows no Approve to its person when the request needs a right they lack', async () => {
    mounted = await mount(MasterPanel, props([request({ yours: true, may_approve: false })]));
    const row = mounted.host.querySelector('[data-testid="master-request-7"]');
    expect(row).not.toBeNull();
    expect(row?.querySelector('[data-testid="master-request-approve"]')).toBeNull();
    expect(row?.querySelector('[data-testid="master-request-deny"]')).not.toBeNull();
  });
});
