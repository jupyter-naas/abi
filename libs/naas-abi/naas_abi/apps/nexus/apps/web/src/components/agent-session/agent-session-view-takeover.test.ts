// @vitest-environment jsdom
import { act, createElement, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { errorFromBody, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { emptyView } from '@/lib/agent-sessions/reducer';
import type { AgentSession, SessionState } from '@/lib/agent-sessions/types';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));
const toast = vi.fn();
vi.mock('@/components/ui/toast', () => ({ toast: (input: unknown) => toast(input) }));

const panels: Array<Record<string, unknown>> = [];
vi.mock('./terminal-panel', () => ({
  TerminalPanel: (props: Record<string, unknown>) => {
    panels.push(props);
    return createElement('div', { 'data-testid': 'terminal-panel-stub' });
  },
}));

let session: AgentSession;
const refresh = vi.fn(async () => session);

vi.mock('./use-agent-session', () => ({
  useAgentSession: () => ({ session, view: emptyView(session.state), error: null, follow: 'live', refresh }),
}));

import { AgentSessionView } from './agent-session-view';

function sessionIn(state: SessionState, lease: AgentSession['lease'] = null): AgentSession {
  return {
    id: 's1',
    owner: 'u1',
    workspace_id: 'w1',
    profile_id: 'tui',
    title: 'A session',
    state,
    mode: null,
    agent: null,
    current_turn_id: state === 'running' ? 't1' : null,
    open_requests: [],
    last_seq: 0,
    created_at: '2026-12-09T10:00:00+00:00',
    updated_at: '2026-12-09T10:00:00+00:00',
    last_activity_at: '2026-12-09T10:00:00+00:00',
    machine_id: null,
    direct: false,
    environment_id: null,
    repository: null,
    branch: null,
    lease,
  };
}

let mounted: Mounted | null = null;
let api: AgentSessionsApi;

beforeEach(() => {
  toast.mockReset();
  refresh.mockClear();
  panels.length = 0;
  api = {
    takeOver: vi.fn(async () => sessionIn('taken_over')),
    giveBack: vi.fn(async () => sessionIn('starting')),
    get: vi.fn(async () => session),
  } as unknown as AgentSessionsApi;
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const q = (testId: string) => mounted!.host.querySelector<HTMLButtonElement>(`[data-testid="${testId}"]`);
const dialogButton = (label: string) =>
  Array.from(document.body.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')).find((b) => b.textContent?.includes(label)) ?? null;

async function open(state: SessionState, options: { terminal?: boolean; readOnly?: boolean; me?: string | null; lease?: AgentSession['lease'] } = {}) {
  session = sessionIn(state, options.lease ?? null);
  mounted = await mount(AgentSessionView, {
    sessionId: 's1',
    api,
    readOnly: options.readOnly,
    me: options.me === undefined ? 'u1' : options.me,
    hasTerminal: (id: string) => (id === 'tui' ? (options.terminal ?? true) : false),
  });
  await mounted.flush();
}

describe('AgentSessionView: terminal takeover', () => {
  it('offers "Take over" only for a profile with a terminal, to its owner', async () => {
    await open('idle', { terminal: false });
    expect(q('agent-session-take-over')).toBeNull();
    await mounted!.unmount();
    await open('idle', { readOnly: true });
    expect(q('agent-session-take-over')).toBeNull();
    await mounted!.unmount();
    await open('closed');
    expect(q('agent-session-take-over')).toBeNull();
    await mounted!.unmount();
    await open('idle');
    expect(q('agent-session-take-over')?.textContent).toContain('Take over');
  });

  it('takes over at once when no turn runs', async () => {
    await open('idle');
    await mounted!.click(q('agent-session-take-over'));
    await mounted!.flush();
    expect(api.takeOver).toHaveBeenCalledWith('s1', false);
    expect(document.body.querySelector('[role="dialog"]')).toBeNull();
    expect(refresh).toHaveBeenCalled();
  });

  it('asks before it cancels a running turn', async () => {
    await open('running');
    await mounted!.click(q('agent-session-take-over'));
    expect(api.takeOver).not.toHaveBeenCalled();
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain('The running turn is cancelled.');
    await mounted!.click(dialogButton('Keep the turn'));
    expect(api.takeOver).not.toHaveBeenCalled();
    await mounted!.click(q('agent-session-take-over'));
    await mounted!.click(dialogButton('Cancel the turn and take over'));
    await mounted!.flush();
    expect(api.takeOver).toHaveBeenCalledWith('s1', true);
  });

  it('asks when a turn started since the page read the session', async () => {
    (api.takeOver as ReturnType<typeof vi.fn>).mockRejectedValueOnce(
      errorFromBody(409, { detail: { code: 'TURN_RUNNING', message: 'A turn runs' } }),
    );
    await open('idle');
    await mounted!.click(q('agent-session-take-over'));
    await mounted!.flush();
    expect(document.body.querySelector('[role="dialog"]')?.textContent).toContain('Take over during a turn?');
    expect(toast).not.toHaveBeenCalled();
  });

  it('gives the terminal the place of the text, the conversation a tab, and gives back', async () => {
    const lease = { holder: 'user-1', since: '2026-12-09T10:05:00+00:00' };
    await open('taken_over', { lease });
    expect(mounted!.host.querySelector('[data-testid="terminal-panel-stub"]')).not.toBeNull();
    expect(panels.at(-1)).toMatchObject({ sessionId: 's1' });
    expect(q('agent-session-state')?.textContent).toMatch(/You type in its terminal since \d/);
    // The terminal has the place of the text: the message box, which does not work now, is hidden.
    expect(mounted!.host.querySelector('[data-testid="agent-session-composer"]')?.closest('[hidden]')).not.toBeNull();
    expect(mounted!.host.querySelector('[data-testid="agent-session-timeline"]')).toBeNull();
    // The conversation is the second tab, and the terminal stays connected behind it.
    await mounted!.click([...mounted!.host.querySelectorAll('[role="tab"]')].find((tab) => tab.textContent === 'Conversation') ?? null);
    expect(mounted!.host.querySelector('[data-testid="agent-session-timeline"]')).not.toBeNull();
    expect(mounted!.host.querySelector('[data-testid="terminal-panel-stub"]')?.closest('[hidden]')).not.toBeNull();
    expect(q('agent-session-taken-over-note')).not.toBeNull();
    expect(q('agent-session-take-over')).toBeNull();
    await mounted!.click(q('agent-session-give-back'));
    await mounted!.flush();
    expect(api.giveBack).toHaveBeenCalledWith('s1');
    // Before a retry, the panel reads the session.
    const still = panels.at(-1)!.stillTakenOver as () => Promise<boolean>;
    await expect(still()).resolves.toBe(true);
  });

  it.each([['another person', 'u2'], ['a reader who is not known yet', null]])('does not say "you" to %s', async (_, me) => {
    await open('taken_over', { me, lease: { holder: 'u1', since: '2026-12-09T10:05:00+00:00' } });
    expect(q('agent-session-state')?.textContent).toBe('tui. The owner of the session types in its terminal.');
  });

  it('shows no terminal on a read-only page', async () => {
    await open('taken_over', { readOnly: true });
    expect(mounted!.host.querySelector('[data-testid="terminal-panel-stub"]')).toBeNull();
    expect(q('agent-session-give-back')).toBeNull();
  });

  it('says why the terminal ended once the session is not taken over', async () => {
    await open('taken_over');
    const ended = panels.at(-1)!.onEnded as (reason: string) => void;
    // The give-back moved the session on: the next render reads it so.
    session = sessionIn('starting');
    await act(async () => ended('tui_exit'));
    expect(refresh).toHaveBeenCalled();
    expect(mounted!.host.querySelector('[data-testid="terminal-panel-stub"]')).toBeNull();
    expect(q('agent-session-terminal-end')?.textContent).toContain('The terminal program exited.');
  });
});
