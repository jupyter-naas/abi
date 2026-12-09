// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody, type AgentSessionsApi } from '@/lib/agent-sessions/api';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));
const stream = vi.hoisted(() => ({ status: {} as Record<string, unknown> }));
vi.mock('@/lib/agent-sessions/stream', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/agent-sessions/stream')>();
  return {
    ...real,
    followSession: vi.fn(async (args: { onEvent: (event: unknown) => void }) => {
      args.onEvent({ session_id: 's1', seq: 1, at: '2026-12-09T10:00:00Z', kind: 'status', turn_id: null, data: stream.status });
    }),
  };
});

import { AgentSessionView } from './agent-session-view';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function show(status: Record<string, unknown>, machine: AgentSessionsApi['machine']) {
  stream.status = status;
  const api = { get: vi.fn(), machine: vi.fn(machine) } as unknown as AgentSessionsApi;
  mounted = await mount(AgentSessionView, {
    sessionId: 's1',
    api,
    events: { path: '/api/agent-sessions/s1/stream', title: 'A session' },
  });
  await mounted.flush();
  await mounted.flush();
  return { api, line: () => mounted!.host.querySelector('[data-testid="agent-session-placement"]') };
}

describe('AgentSessionView: where a session on a machine runs', () => {
  it('names the machine, read by its id', async () => {
    const { api, line } = await show(
      { state: 'starting', machine_id: 'm-1', direct: false, detail: 'runs jailed' },
      async () => ({ id: 'm-1', name: 'laptop' }) as never,
    );
    expect(api.machine).toHaveBeenCalledWith('m-1', expect.any(AbortSignal));
    expect(line()?.textContent).toBe('Runs in a sandbox on the machine laptop.');
    expect(line()?.hasAttribute('data-direct')).toBe(false);
  });

  it('says why a direct start runs in a sandbox, with no name when the machine cannot be read', async () => {
    const { line } = await show(
      { state: 'starting', machine_id: 'm-1', direct: false, direct_refused: ['machine'] },
      async () => {
        throw errorFromBody(404, { detail: 'Not found' });
      },
    );
    expect(line()?.textContent).toContain('Runs in a sandbox on an enrolled machine: direct mode was asked');
    expect(line()?.textContent).toContain('--allow-direct');
    expect(line()?.hasAttribute('data-refused')).toBe(true);
  });

  it('shows a direct run, and nothing for a session on ABI', async () => {
    const direct = await show({ state: 'starting', machine_id: 'm-1', direct: true }, async () => ({ id: 'm-1', name: 'desk' }) as never);
    expect(direct.line()?.textContent).toBe('Runs directly as you on the machine desk, with no sandbox.');
    expect(direct.line()?.hasAttribute('data-direct')).toBe(true);
    await mounted?.unmount();
    mounted = null;
    const hosted = await show({ state: 'starting', detail: 'starting' }, async () => ({ id: 'x', name: 'x' }) as never);
    expect(hosted.line()).toBeNull();
    expect(hosted.api.machine).not.toHaveBeenCalled();
  });
});
