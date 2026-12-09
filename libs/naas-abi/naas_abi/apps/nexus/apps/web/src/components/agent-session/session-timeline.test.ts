// @vitest-environment jsdom
import { act, createElement, useState } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { emptyView, reduceEvents, reduceSession, type SessionView } from '@/lib/agent-sessions/reducer';
import type { SessionEvent } from '@/lib/agent-sessions/types';
import { SessionTimeline } from './session-timeline';

let seq = 0;
function ev(kind: string, data: Record<string, unknown>, turn_id: string | null = 't1'): SessionEvent {
  seq += 1;
  return { session_id: 's1', seq, at: '2026-12-07T10:00:00+00:00', kind, turn_id, data };
}

let mounted: Mounted | null = null;
let setView: (view: SessionView) => void = () => undefined;

function Harness({ initial }: { initial: SessionView }) {
  const [view, set] = useState(initial);
  setView = set;
  return createElement(SessionTimeline, { view, readOnly: false, currentUserId: 'u1', onAnswer: async () => true });
}

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

describe('SessionTimeline', () => {
  it('keeps the state of the items after a plan when a new plan comes', async () => {
    seq = 0;
    const first = reduceEvents(emptyView(), [
      ev('turn_start', { turn_id: 't1' }),
      ev('plan', { entries: [{ content: 'Read', priority: 'high', status: 'in_progress' }] }),
      ev('tool_call', { tool_call_id: 'c1', title: 'Run ls', kind: 'execute', status: 'completed', input: { command: 'ls' }, output: null, content: [], locations: [] }),
      ev('question', { request_id: 'r1', message: 'Which colour?', schema: { type: 'object', properties: { colour: { type: 'string' } } } }),
    ]);
    mounted = await mount(Harness, { initial: first });
    const host = mounted.host;

    const input = host.querySelector<HTMLInputElement>('[data-request-id="r1"] input')!;
    await mounted.type(input, 'teal');
    const toolHead = host.querySelector<HTMLElement>('[data-tool-call-id="c1"] [aria-expanded]')!;
    await mounted.click(toolHead);
    expect(toolHead.getAttribute('aria-expanded')).toBe('true');

    // A new plan replaces the old one, at the end of the turn: the items after it move up.
    const second = reduceSession(first, ev('plan', { entries: [{ content: 'Read', priority: 'high', status: 'completed' }] }));
    expect(second.turns[0].items.map((i) => i.type)).toEqual(['tool', 'request', 'plan']);
    await act(async () => setView(second));

    const inputAfter = host.querySelector<HTMLInputElement>('[data-request-id="r1"] input')!;
    expect(inputAfter).toBe(input);
    expect(inputAfter.value).toBe('teal');
    const toolHeadAfter = host.querySelector<HTMLElement>('[data-tool-call-id="c1"] [aria-expanded]')!;
    expect(toolHeadAfter).toBe(toolHead);
    expect(toolHeadAfter.getAttribute('aria-expanded')).toBe('true');
    expect(host.querySelectorAll('[data-plan]')).toHaveLength(1);
  });

  it('shows a chip for each file of a message, read only too', async () => {
    seq = 0;
    const view = reduceEvents(emptyView(), [
      ev('user_message', {
        content: [
          { type: 'text', text: 'files' },
          { type: 'resource_link', uri: 'file:///sandbox/.pastes/s1/0123456789ab/report.pdf', name: 'report.pdf', mimeType: 'application/pdf', size: 2048 },
          { type: 'resource_link', uri: 'file:///sandbox/.pastes/s1/abcdef012345/pasted.png', name: 'pasted.png', mimeType: 'image/png', size: 300 },
        ],
      }),
      ev('turn_start', { turn_id: 't1' }),
    ]);
    for (const readOnly of [false, true]) {
      mounted = await mount(SessionTimeline, { view, readOnly, currentUserId: 'u1', onAnswer: async () => true });
      const user = mounted.host.querySelector('.agent-session-user')!;
      const chips = Array.from(user.querySelectorAll('[data-testid="agent-session-file"]'));
      expect(chips.map((c) => c.querySelector('.agent-session-file-name')?.textContent)).toEqual(['report.pdf', 'pasted.png']);
      expect(chips[0].textContent).toContain('2.0 KB');
      expect(user.querySelector('[data-testid="agent-session-file-remove"]')).toBeNull();
      await mounted.unmount();
      mounted = null;
    }
  });
});

