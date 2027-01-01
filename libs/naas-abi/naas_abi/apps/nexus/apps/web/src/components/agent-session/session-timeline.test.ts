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
  it('says one time that the agent stopped', async () => {
    const stopped = (reason: string) => reduceEvents(emptyView(), [ev('turn_start', { turn_id: 't1' }), ev('status', { state: 'stopped' }), ev('turn_end', { turn_id: 't1', stop_reason: reason })]);
    const lines = () => Array.from(mounted!.host.querySelectorAll('.agent-session-status-line')).map((line) => line.textContent);
    mounted = await mount(Harness, { initial: stopped('cancelled') });
    expect(lines()).toEqual(['The agent stopped']);
    await act(async () => setView(stopped('max_tokens')));
    expect(lines()).toEqual(['The agent stopped', 'Max tokens']);
  });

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
    const fold = () => host.querySelector<HTMLElement>('[data-steps] > [aria-expanded]')!;
    await mounted.click(fold());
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
    expect(fold().getAttribute('aria-expanded')).toBe('true');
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


describe('SessionTimeline: terminal takeover', () => {
  it('shows the takeover and give-back rows, and marks the TUI\'s turns "From the terminal"', async () => {
    seq = 0;
    const view = reduceEvents(emptyView(), [
      ev('user_message', { content: [{ type: 'text', text: 'from the agent page' }] }),
      ev('turn_end', { turn_id: 't1', stop_reason: 'cancelled' }),
      ev('takeover', { by: 'user-1', turn_cancelled: true }, null),
      ev('user_message', { content: [{ type: 'text', text: 'typed in the TUI' }], source: 'terminal' }, null),
      ev('text', { role: 'thought', text: 'Thinking.', source: 'terminal' }, null),
      ev('text', { role: 'agent', text: 'Hello from the TUI.', source: 'terminal' }, null),
      ev('give_back', { reason: 'tui_exit', by: 'user-1', import: 'done', count: 2 }, null),
      ev('give_back', { reason: 'button', by: 'user-1', import: 'skipped', count: 0 }, null),
    ]);
    mounted = await mount(Harness, { initial: view });
    const host = mounted.host;
    expect(host.querySelector('[data-kind="takeover"]')?.textContent).toBe(
      'Taken over in the terminal (the running turn was cancelled)',
    );
    const rows = Array.from(host.querySelectorAll('[data-kind="give_back"]')).map((row) => row.textContent);
    expect(rows).toEqual([
      'Given back to the agent: the terminal program exited (2 events from the terminal)',
      "Given back to the agent (the terminal’s turns could not be added here)",
    ]);
    const marked = Array.from(host.querySelectorAll('[data-source="terminal"]'));
    expect(marked.map((node) => node.className)).toEqual(['agent-session-user', '', 'agent-session-agent']);
    expect(marked[1].querySelector('[data-thought]')?.textContent).toBe('What the agent thought');
    for (const node of marked) {
      expect(node.querySelector('[data-testid="agent-session-from-terminal"]')?.textContent).toBe('From the terminal');
    }
    // The agent page's own message has no mark.
    const own = Array.from(host.querySelectorAll('.agent-session-user')).find((n) => n.textContent?.includes('from the agent page'));
    expect(own?.querySelector('[data-testid="agent-session-from-terminal"]')).toBeNull();
  });
});
