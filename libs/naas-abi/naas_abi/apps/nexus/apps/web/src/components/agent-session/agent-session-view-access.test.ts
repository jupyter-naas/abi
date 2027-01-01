// @vitest-environment jsdom
import { createElement, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession, SessionEvent } from '@/lib/agent-sessions/types';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));

// The stream: the test sends each event (`push`); it ends with the page.
const stream = vi.hoisted(() => ({ onEvent: null as ((event: SessionEvent) => void) | null }));
vi.mock('@/lib/agent-sessions/stream', () => ({
  readWithRetry: (read: (signal: AbortSignal) => Promise<unknown>) => read(new AbortController().signal),
  followSession: ({ onEvent, signal }: { onEvent: (event: SessionEvent) => void; signal: AbortSignal }) => {
    stream.onEvent = onEvent;
    return new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()));
  },
}));

import { AgentSessionView } from './agent-session-view';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  stream.onEvent = null;
  document.body.innerHTML = '';
});

const SESSION: AgentSession = {
  id: 's1',
  owner: 'u1',
  workspace_id: 'w1',
  profile_id: 'p1',
  title: 'A session',
  state: 'idle' as AgentSession['state'],
  mode: null,
  agent: null,
  current_turn_id: null,
  open_requests: [],
  last_seq: 0,
  created_at: '2026-12-07T10:00:00Z',
  updated_at: '2026-12-07T10:00:00Z',
  last_activity_at: '2026-12-07T10:00:00Z',
  machine_id: null,
  direct: false,
  environment_id: 'sb-1',
  repository: null,
  branch: null,
};

let seq = 0;
function event(kind: string, data: Record<string, unknown>, turnId: string | null = null): SessionEvent {
  seq += 1;
  return { session_id: 's1', seq, at: '2026-12-07T10:00:00Z', kind, turn_id: turnId, data };
}

function accessRequest(id: string): SessionEvent {
  return event('access_request', {
    request_id: id,
    host: `${id}.example.com`,
    port: 443,
    binary: '/usr/bin/curl',
    rule: { protocol: 'rest', access: 'read-write' },
  });
}

async function push(m: Mounted, ...events: SessionEvent[]) {
  for (const e of events) stream.onEvent?.(e);
  await m.flush();
}

function fakeApi(over: Partial<AgentSessionsApi> = {}): AgentSessionsApi {
  return {
    get: vi.fn(async () => SESSION),
    accessRights: vi.fn(async () => ({ approve: true, allow_in_workspace: false, reject: true })),
    answerAccess: vi.fn(async () => ({})),
    ...over,
  } as unknown as AgentSessionsApi;
}

const card = (m: Mounted, id: string) => m.host.querySelector(`[data-request-id="${id}"]`) as HTMLElement;
const buttonsOf = (el: Element) => [...el.querySelectorAll('button')].map((b) => b.textContent?.trim());

describe('AgentSessionView: access requests', () => {
  it('reads the rights again on the next access request after a failed read', async () => {
    seq = 0;
    const accessRights = vi
      .fn()
      .mockRejectedValueOnce(errorFromBody(502, { detail: 'Bad gateway' }))
      .mockResolvedValue({ approve: true, allow_in_workspace: false, reject: true });
    mounted = await mount(AgentSessionView, { sessionId: 's1', api: fakeApi({ accessRights } as Partial<AgentSessionsApi>) });
    await mounted.flush();
    await push(mounted, accessRequest('ar_1'));
    expect(accessRights).toHaveBeenCalledTimes(1);
    // Not read: no button, and no wrong "approve: false" kept for good.
    expect(buttonsOf(card(mounted, 'ar_1'))).toEqual([]);
    await push(mounted, accessRequest('ar_2'));
    expect(accessRights).toHaveBeenCalledTimes(2);
    expect(buttonsOf(card(mounted, 'ar_2'))).toEqual(['Allow in this sandbox', 'Reject']);
    expect(buttonsOf(card(mounted, 'ar_1'))).toEqual(['Allow in this sandbox', 'Reject']);
  });

  it('stops the spinner on a 409, and says the request is not open', async () => {
    seq = 0;
    const answerAccess = vi.fn(async () => {
      throw errorFromBody(409, {
        detail: { code: 'ACCESS_REQUEST_NOT_OPEN', message: 'the sandbox does not hold it any more' },
      });
    });
    mounted = await mount(AgentSessionView, { sessionId: 's1', api: fakeApi({ answerAccess } as Partial<AgentSessionsApi>) });
    await mounted.flush();
    await push(mounted, accessRequest('ar_1'));
    await mounted.click(card(mounted, 'ar_1').querySelector('button'));
    await mounted.flush();
    expect(answerAccess).toHaveBeenCalledWith('w1', 'ar_1', { session_id: 's1', decision: 'approve', scope: 'sandbox' });
    const shown = card(mounted, 'ar_1');
    expect(buttonsOf(shown)).toEqual([]);
    expect(shown.querySelector('svg.animate-spin')).toBeNull();
    expect(shown.textContent).toContain('This request is not open any more.');
    // The service closed it: its event closes the card.
    await push(
      mounted,
      event('access_answer', { request_id: 'ar_1', outcome: 'closed', scope: null, by: null, reason: 'The sandbox is gone' }),
    );
    expect(card(mounted, 'ar_1').querySelector('[data-answer]')?.textContent).toBe('Closed with no answer: The sandbox is gone');
  });

  it('does not count the access requests as answers the agent waits for', async () => {
    seq = 0;
    mounted = await mount(AgentSessionView, { sessionId: 's1', api: fakeApi(), me: 'u1' });
    await mounted.flush();
    await push(mounted, accessRequest('ar_1'));
    expect(mounted.host.textContent).not.toContain('The agent waits for your answer');
    await push(mounted, event('turn_start', { turn_id: 't1' }, 't1'), event('question', { request_id: 'q1', message: 'Which?' }, 't1'), event('status', { state: 'waiting' }));
    expect(mounted.host.querySelector('[data-testid="agent-session-state"]')?.textContent).toContain('The agent waits for your answer.');
    const box = mounted.host.querySelector<HTMLTextAreaElement>('[data-testid="agent-session-composer"]')!;
    expect(box.disabled).toBe(true);
    expect(box.placeholder).toBe('Answer the question first');
  });
});
