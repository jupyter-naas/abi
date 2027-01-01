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
      const event = (seq: number, kind: string, data: Record<string, unknown>) =>
        args.onEvent({ session_id: 's1', seq, at: '2026-12-01T10:00:00Z', kind, turn_id: null, data });
      event(1, 'status', { state: 'running' });
      const model = { asked: 'claude-sonnet-5', value: 'claude-sonnet-5', source: 'used', refused: false };
      const effort = { asked: 'high', value: 'high', source: 'used', refused: false };
      event(2, 'agent_settings', { program: 'Claude Code', model, effort });
      event(3, 'agent_settings', { program: 'Claude Code', model, effort: { ...effort, value: 'low' } });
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
    expect(mounted.host.querySelector('[data-testid="agent-session-state"] [data-state-sign="run"]')).not.toBeNull();
    // No words beside the sign say the state: the sign says it to a screen reader.
    const sign = mounted.host.querySelector('[data-testid="agent-session-state"] [data-state-sign]')!;
    expect([sign.getAttribute('role'), sign.getAttribute('aria-label')]).toEqual(['img', 'The agent works.']);
    // What the agent works with comes from the events: the reader needs no right on the session.
    const facts = mounted.host.querySelector('[data-testid="agent-session-agent-facts"]')!;
    expect([...facts.querySelectorAll('dd')].map((value) => value.textContent)).toEqual(['Claude Code', 'Sonnet 5', 'Low (asked for High)']);
    expect(mounted.host.querySelector('[data-kind="settings"]')?.textContent).toBe('Effort: Low');
    expect(mounted.host.querySelector('[data-read-only]')).not.toBeNull();
    expect(mounted.host.querySelector('[data-testid="agent-session-composer"]')).toBeNull();
    expect(mounted.host.querySelector('[data-testid="agent-session-stop"]')).toBeNull();
    expect(mounted.host.querySelector('[data-testid="agent-session-menu"]')).toBeNull();
  });
});
