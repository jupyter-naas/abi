// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));
const followed = vi.hoisted(() => ({ args: null as null | Record<string, unknown> }));
vi.mock('@/lib/agent-sessions/stream', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/agent-sessions/stream')>();
  return {
    ...real,
    followSession: vi.fn(async (args: Record<string, unknown> & { onEvent: (event: unknown) => void }) => {
      followed.args = args;
      args.onEvent({ session_id: 's1', seq: 1, at: '2026-12-01T10:00:00Z', kind: 'status', turn_id: null, data: { state: 'running' } });
    }),
  };
});

import { AgentSessionView } from './agent-session-view';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  followed.args = null;
  document.body.innerHTML = '';
});

describe("AgentSessionView: another stream of the session's events (a work run's)", () => {
  it('reads no session, follows the given path, and shows no write control', async () => {
    const api = { get: vi.fn(), cancel: vi.fn(), prompt: vi.fn() } as unknown as AgentSessionsApi;
    mounted = await mount(AgentSessionView, {
      sessionId: 's1',
      api,
      events: { path: '/api/work/tasks/7/runs/r1/events', title: 'Scoping agent', subtitle: 'Scoping · Running' },
    });
    await mounted.flush();
    expect(api.get).not.toHaveBeenCalled();
    expect(followed.args).toMatchObject({ sessionId: 's1', path: '/api/work/tasks/7/runs/r1/events', afterSeq: 0 });
    expect(mounted.host.querySelector('.agent-session-title')?.textContent).toBe('Scoping agent');
    expect(mounted.host.textContent).toContain('Scoping · Running');
    expect(mounted.host.querySelector('[data-testid="agent-session-state"]')?.textContent).toContain('Running');
    expect(mounted.host.querySelector('[data-read-only]')).not.toBeNull();
    expect(mounted.host.querySelector('[data-testid="agent-session-composer"]')).toBeNull();
    expect(mounted.host.querySelector('[data-testid="agent-session-stop"]')).toBeNull();
    expect(mounted.host.querySelector('[data-testid="agent-session-menu"]')).toBeNull();
  });
});
