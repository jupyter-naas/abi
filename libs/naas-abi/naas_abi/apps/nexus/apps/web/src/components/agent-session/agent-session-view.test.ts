// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { AgentSessionApiError, errorFromBody, type AgentSessionsApi } from '@/lib/agent-sessions/api';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));

import { AgentSessionView } from './agent-session-view';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

function apiThatRefuses(error: AgentSessionApiError) {
  return { get: vi.fn(async () => Promise.reject(error)) } as unknown as AgentSessionsApi;
}

describe('AgentSessionView: a session that cannot be opened', () => {
  it("shows the not-found state for another person's session (the API gives 404)", async () => {
    const api = apiThatRefuses(errorFromBody(404, { detail: 'Not found' }));
    mounted = await mount(AgentSessionView, { sessionId: 'not-mine', api, listHref: '/workspace/w1/agent-sessions' });
    await mounted.flush();
    const missing = mounted.host.querySelector('.agent-session-missing');
    expect(missing?.textContent).toContain('This session was not found');
    expect(missing?.textContent).toContain('It does not exist, or it is not yours.');
    expect(missing?.querySelector('a')?.getAttribute('href')).toBe('/workspace/w1/agent-sessions');
    // A refusal that a new read does not change: one read, no stream.
    expect(api.get).toHaveBeenCalledTimes(1);
    expect(mounted.host.querySelector('[data-testid="agent-session-composer"]')).toBeNull();
  });

  it('says the person may not open it on a 403', async () => {
    const api = apiThatRefuses(errorFromBody(403, { detail: { code: 'FORBIDDEN', message: 'no' } }));
    mounted = await mount(AgentSessionView, { sessionId: 's1', api });
    await mounted.flush();
    expect(mounted.host.textContent).toContain('You may not open this session.');
  });
});
