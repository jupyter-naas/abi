// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import {
  emptyView,
  giveBackReasonLabel,
  openRequests,
  reduceEvents,
  reduceSession,
  stopReasonLabel,
  type SessionView,
} from './reducer';
import type { SessionEvent } from './types';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

let seq = 0;
function ev(kind: string, data: Record<string, unknown>, turn_id: string | null = 't1'): SessionEvent {
  seq += 1;
  return { session_id: 's1', seq, at: '2026-12-07T10:00:00+00:00', kind, turn_id, data };
}

function fresh(): void {
  seq = 0;
}

const items = (view: SessionView, turn = 0) => view.turns[turn].items;

describe('reduceSession', () => {
  it('shows each event kind', () => {
    fresh();
    const events = [
      ev('status', { state: 'starting', detail: null }, null),
      ev('status', { state: 'idle', detail: null }, null),
      ev('user_message', { content: [{ type: 'text', text: 'do it' }] }),
      ev('turn_start', { turn_id: 't1' }),
      ev('status', { state: 'running', detail: null }, null),
      ev('text', { role: 'thought', text: 'Thinking.' }),
      ev('text', { role: 'agent', text: 'Hello ' }),
      ev('text', { role: 'agent', text: 'world' }),
      ev('tool_call', { tool_call_id: 'c1', title: 'Run ls', kind: 'execute', status: 'pending', input: { command: 'ls' }, output: null, content: [], locations: [{ path: '/sandbox', line: null }] }),
      ev('diff', { tool_call_id: 'c1', path: '/a.md', old_text: 'a\n', new_text: 'b\n' }),
      ev('plan', { entries: [{ content: 'Read', priority: 'high', status: 'completed' }] }),
      ev('permission', { request_id: 'r1', tool_call_id: 'c1', title: 'Run rm', options: [{ id: 'allow', name: 'Allow once', kind: 'allow_once' }] }),
      ev('question', { request_id: 'r2', message: 'Which colour?', schema: { type: 'object', properties: { colour: { type: 'string' } } } }),
      ev('usage', { context: { used: 1200, size: 200000 }, cost: { amount: 0.01, currency: 'USD' } }),
      ev('mode', { mode: 'auto' }),
      ev('mode', { mode: 'default' }),
      ev('error', { code: 'acp_error', message: 'boom', stderr: 'tail' }),
      ev('usage', { tokens: { input: 20, output: 10, total: 30 } }),
      ev('turn_end', { turn_id: 't1', stop_reason: 'end_turn' }),
    ];
    const view = reduceEvents(emptyView(), events);
    expect(view.lastSeq).toBe(events.length);
    expect(view.state).toBe('running');
    expect(view.mode).toBe('default');
    expect(view.usage).toEqual({ context: { used: 1200, size: 200000 }, cost: { amount: 0.01, currency: 'USD' } });
    const turn = view.turns.find((t) => t.id === 't1')!;
    expect(turn.end).toEqual({ seq: events.length, stopReason: 'end_turn' });
    expect(turn.tokens).toEqual({ input: 20, output: 10, total: 30 });
    expect(turn.items.map((i) => i.type)).toEqual(['user', 'text', 'text', 'tool', 'plan', 'request', 'request', 'mode', 'error']);
    expect(turn.items[0]).toMatchObject({ type: 'user', text: 'do it' });
    expect(turn.items[1]).toMatchObject({ type: 'text', role: 'thought', text: 'Thinking.' });
    expect(turn.items[2]).toMatchObject({ type: 'text', role: 'agent', text: 'Hello world' });
    expect(view.tools.c1.diffs).toHaveLength(1);
    expect(view.tools.c1.locations).toEqual([{ path: '/sandbox', line: null }]);
    expect(turn.items[7]).toMatchObject({ type: 'mode', mode: 'default' });
    // The turn's end closes what still waited.
    expect(view.openRequests).toEqual([]);
    expect(view.requests.r1.closed).toBe(true);
    expect(view.requests.r2.closed).toBe(true);
  });

  it('makes one step of a tool call and two updates', () => {
    fresh();
    const view = reduceEvents(emptyView(), [
      ev('tool_call', { tool_call_id: 'c1', title: 'Run ls', kind: 'execute', status: 'pending', input: { command: 'ls' }, output: null, content: [], locations: [] }),
      ev('tool_call', { tool_call_id: 'c1', update: true, status: 'in_progress' }),
      ev('tool_call', { tool_call_id: 'c1', update: true, status: 'completed', output: { exit: 0 }, content: [{ type: 'text', text: 'README.md' }] }),
    ]);
    expect(items(view).filter((i) => i.type === 'tool')).toHaveLength(1);
    expect(view.tools.c1).toMatchObject({
      title: 'Run ls',
      kind: 'execute',
      status: 'completed',
      input: { command: 'ls' },
      output: { exit: 0 },
      content: [{ type: 'text', text: 'README.md' }],
    });
  });

  it('keeps only the latest plan of a turn, at its latest place', () => {
    fresh();
    const view = reduceEvents(emptyView(), [
      ev('plan', { entries: [{ content: 'A', status: 'pending' }] }),
      ev('text', { role: 'agent', text: 'x' }),
      ev('plan', { entries: [{ content: 'A', status: 'completed' }, { content: 'B', status: 'in_progress' }] }),
    ]);
    const plans = items(view).filter((i) => i.type === 'plan');
    expect(plans).toHaveLength(1);
    expect(items(view).map((i) => i.type)).toEqual(['text', 'plan']);
    expect(plans[0]).toMatchObject({ entries: [{ content: 'A', status: 'completed' }, { content: 'B', status: 'in_progress' }] });
  });

  it('closes a permission card with its answer', () => {
    fresh();
    let view = reduceEvents(emptyView(), [
      ev('permission', { request_id: 'r1', title: 'Run rm', options: [{ id: 'allow', name: 'Allow once', kind: 'allow_once' }, { id: 'reject', name: 'Reject', kind: 'reject_once' }] }),
    ]);
    expect(openRequests(view).map((r) => r.requestId)).toEqual(['r1']);
    view = reduceSession(view, ev('permission_answer', { request_id: 'r1', outcome: 'selected', option_id: 'allow', by: 'user-1' }));
    expect(view.openRequests).toEqual([]);
    expect(view.requests.r1.answer).toEqual({ outcome: 'selected', optionId: 'allow', by: 'user-1' });
  });

  it('closes the open cards on a cancel', () => {
    fresh();
    const view = reduceEvents(emptyView(), [
      ev('permission', { request_id: 'r1', title: 'Run rm', options: [] }),
      ev('question', { request_id: 'r2', message: 'Which?' }),
      ev('permission_answer', { request_id: 'r1', outcome: 'cancelled', by: 'service' }),
      ev('question_answer', { request_id: 'r2', action: 'cancel', by: 'service' }),
      ev('turn_end', { turn_id: 't1', stop_reason: 'cancelled' }),
    ]);
    expect(view.openRequests).toEqual([]);
    expect(view.requests.r1.answer).toMatchObject({ outcome: 'cancelled' });
    expect(view.requests.r2.answer).toMatchObject({ action: 'cancel' });
    expect(stopReasonLabel(view.turns[0].end!.stopReason)).toBe('Stopped');
  });

  it('gives the same view for the same events two times (a replay)', () => {
    fresh();
    const events = [
      ev('user_message', { content: 'hi' }),
      ev('text', { role: 'agent', text: 'a' }),
      ev('text', { role: 'agent', text: 'b' }),
      ev('tool_call', { tool_call_id: 'c1', title: 'T', status: 'pending' }),
      ev('turn_end', { turn_id: 't1', stop_reason: 'end_turn' }),
    ];
    const once = reduceEvents(emptyView(), events);
    const twice = reduceEvents(once, events);
    expect(twice).toBe(once);
    // A reconnect from the middle sends some again, then the new ones.
    const partial = reduceEvents(emptyView(), events.slice(0, 3));
    const resumed = reduceEvents(partial, events.slice(1));
    expect(resumed).toEqual(once);
  });

  it('shows an unknown kind as a generic row', () => {
    fresh();
    const view = reduceSession(emptyView(), ev('access_request', { what: 'network' }));
    expect(items(view)).toEqual([{ type: 'unknown', seq: 1, kind: 'access_request', data: { what: 'network' } }]);
  });

  it('puts the events of two turns in two turns', () => {
    fresh();
    const view = reduceEvents(emptyView(), [
      ev('user_message', { content: 'one' }, 't1'),
      ev('text', { role: 'agent', text: 'a' }, 't1'),
      ev('turn_end', { turn_id: 't1', stop_reason: 'end_turn' }, 't1'),
      ev('status', { state: 'stopped', detail: 'idle' }, null),
      ev('user_message', { content: 'two' }, 't2'),
      ev('text', { role: 'agent', text: 'b' }, 't2'),
    ]);
    expect(view.turns.map((t) => t.id)).toEqual(['t1', null, 't2']);
    expect(view.turns[2].items.map((i) => i.type)).toEqual(['user', 'text']);
    expect(view.turns[1].items[0]).toMatchObject({ type: 'status', state: 'stopped' });
    expect(view.state).toBe('stopped');
  });

  it('marks a cut field', () => {
    fresh();
    const view = reduceSession(emptyView(), ev('text', { role: 'agent', text: 'long', truncated: true }));
    expect(items(view)[0]).toMatchObject({ truncated: true });
  });

  it('shows an access request until its answer, across turns and a stop', () => {
    fresh();
    const start = ev('turn_start', { turn_id: 't1' });
    const request = ev(
      'access_request',
      {
        request_id: 'ar_1',
        host: 'api.example.com',
        port: 443,
        binary: '/usr/bin/curl',
        rule: { name: 'allow_api', host: 'api.example.com', port: 443, protocol: 'rest', access: 'read-write', binaries: ['/usr/bin/curl'] },
        container: 'abi:nexus:workspace/w1',
        sandbox: 'sb-1',
      },
      null,
    );
    let view = reduceEvents(emptyView(), [
      start,
      request,
      ev('turn_end', { turn_id: 't1', stop_reason: 'end_turn' }),
      ev('status', { state: 'stopped', detail: null }, null),
    ]);
    const open = view.requests.ar_1;
    expect(open.kind).toBe('access');
    expect(open.kind === 'access' && [open.host, open.port, open.binary, open.rule.access]).toEqual([
      'api.example.com',
      443,
      '/usr/bin/curl',
      'read-write',
    ]);
    expect(view.openRequests).toEqual(['ar_1']);
    expect(open.closed).toBe(false);

    view = reduceSession(view, ev('access_answer', { request_id: 'ar_1', outcome: 'approved', scope: 'workspace', by: 'p1' }, null));
    const answered = view.requests.ar_1;
    expect(answered.kind === 'access' && answered.answer).toEqual({
      outcome: 'approved',
      scope: 'workspace',
      by: 'p1',
      reason: null,
    });
    expect(openRequests(view)).toEqual([]);
  });

  it('closes an access request that the service closed with no answer, with its reason', () => {
    fresh();
    const view = reduceEvents(emptyView(), [
      ev('access_request', { request_id: 'ar_3', host: 'x.example.com', port: 443, binary: '/usr/bin/curl', rule: {} }, null),
      ev('access_answer', { request_id: 'ar_3', outcome: 'closed', scope: null, by: null, reason: 'The sandbox is gone' }, null),
    ]);
    const closed = view.requests.ar_3;
    expect(closed.kind === 'access' && closed.answer).toEqual({
      outcome: 'closed',
      scope: null,
      by: null,
      reason: 'The sandbox is gone',
    });
    expect(view.openRequests).toEqual([]);
  });

  it('closes an open access request with the session', () => {
    fresh();
    const view = reduceEvents(emptyView(), [
      ev('access_request', { request_id: 'ar_2', host: 'x.example.com', port: 443, binary: '/usr/bin/curl', rule: {} }, null),
      ev('status', { state: 'closed', detail: null }, null),
    ]);
    expect(view.requests.ar_2.closed).toBe(true);
    expect(view.openRequests).toEqual([]);
  });

  it('closes the open requests when the session stops', () => {
    fresh();
    const view = reduceEvents(emptyView(), [
      ev('question', { request_id: 'r1', message: 'Q' }),
      ev('status', { state: 'closed', detail: null }, null),
    ]);
    expect(view.openRequests).toEqual([]);
    expect(view.requests.r1.closed).toBe(true);
    expect(view.state).toBe('closed');
  });
});

describe('stopReasonLabel', () => {
  it('says each stop reason in words', () => {
    expect(['end_turn', 'cancelled', 'interrupted', 'error', 'max_tokens', 'refusal'].map(stopReasonLabel)).toEqual([
      'Done',
      'Stopped',
      'Interrupted by a restart',
      'Error',
      'Max tokens',
      'Refused',
    ]);
  });

  it('keeps the file links of a message, once each, after a replay', () => {
    fresh();
    const report = { type: 'resource_link', uri: 'file:///sandbox/.pastes/s1/0123456789ab/report.pdf', name: 'report.pdf', mimeType: 'application/pdf', size: 2048 };
    const shot = { type: 'resource_link', uri: 'file:///sandbox/.pastes/s1/abcdef012345/pasted.png', name: 'pasted.png' };
    const events = [
      ev('user_message', { content: [{ type: 'text', text: 'files' }, report, shot, { type: 'resource_link', name: 'no uri' }] }),
      ev('user_message', { content: [report] }, 't2'),
    ];
    const view = reduceEvents(emptyView(), events);
    expect(items(view)[0]).toMatchObject({
      type: 'user',
      text: 'files',
      files: [
        { uri: report.uri, name: 'report.pdf', mimeType: 'application/pdf', size: 2048 },
        { uri: shot.uri, name: 'pasted.png', mimeType: null, size: null },
      ],
    });
    expect(items(view, 1)[0]).toMatchObject({ type: 'user', text: '', files: [{ name: 'report.pdf' }] });
    // The stream gives the stored events again after a reconnect: nothing doubles.
    const replayed = reduceEvents(view, events);
    expect(replayed).toBe(view);
  });
});

describe('terminal takeover', () => {
  it('shows the takeover and the give-back as rows, and the TUI\'s turns marked "from the terminal"', () => {
    fresh();
    const view = reduceEvents(emptyView(), [
      ev('user_message', { content: [{ type: 'text', text: 'wait' }] }),
      ev('turn_start', { turn_id: 't1' }),
      ev('turn_end', { turn_id: 't1', stop_reason: 'cancelled' }),
      ev('status', { state: 'taken_over', detail: 'taken over by user-1' }, null),
      ev('takeover', { by: 'user-1', turn_cancelled: true }, null),
      ev('user_message', { content: [{ type: 'text', text: 'text' }], source: 'terminal' }, null),
      ev('text', { role: 'agent', text: 'Hello from ', source: 'terminal' }, null),
      ev('text', { role: 'agent', text: 'the TUI.', source: 'terminal' }, null),
      ev('tool_call', { tool_call_id: 'c9', title: 'Run ls', kind: 'execute', status: 'completed', source: 'terminal' }, null),
      ev('plan', { entries: [{ content: 'Read', status: 'completed' }], source: 'terminal' }, null),
      ev('status', { state: 'starting', detail: 'give back' }, null),
      ev('give_back', { reason: 'button', by: 'user-1', import: 'done', count: 5 }, null),
      ev('status', { state: 'idle', detail: null }, null),
    ]);
    expect(view.state).toBe('idle');
    expect(view.turns[0].end).toMatchObject({ stopReason: 'cancelled' });
    const between = view.turns[1];
    expect(between.id).toBeNull();
    expect(between.items.map((i) => i.type)).toEqual(['takeover', 'user', 'text', 'tool', 'plan', 'give_back']);
    expect(between.items[0]).toEqual({ type: 'takeover', seq: 5, by: 'user-1', turnCancelled: true });
    expect(between.items[1]).toMatchObject({ type: 'user', text: 'text', fromTerminal: true });
    expect(between.items[2]).toMatchObject({ type: 'text', text: 'Hello from the TUI.', fromTerminal: true });
    expect(between.items[3]).toMatchObject({ type: 'tool', fromTerminal: true });
    expect(between.items[4]).toMatchObject({ type: 'plan', fromTerminal: true });
    expect(between.items[5]).toEqual({ type: 'give_back', seq: 12, reason: 'button', by: 'user-1', import: 'done', count: 5 });
    // The agent's own items are not marked.
    expect(view.turns[0].items[0]).toMatchObject({ type: 'user', fromTerminal: false });
  });

  it('keeps the state taken_over, and does not join a terminal text to an agent text', () => {
    fresh();
    let view = reduceEvents(emptyView(), [ev('status', { state: 'taken_over', detail: null }, null)]);
    expect(view.state).toBe('taken_over');
    view = reduceEvents(view, [
      ev('text', { role: 'agent', text: 'agent ' }, null),
      ev('text', { role: 'agent', text: 'terminal', source: 'terminal' }, null),
    ]);
    const texts = view.turns[0].items.filter((i) => i.type === 'text');
    expect(texts).toHaveLength(2);
    expect(texts.map((t) => t.type === 'text' && t.fromTerminal)).toEqual([false, true]);
  });

  it('reads a give-back with no import, and the reasons in words', () => {
    fresh();
    const view = reduceSession(emptyView(), ev('give_back', { reason: 'close', import: 'none' }, null));
    expect(view.turns[0].items[0]).toEqual({ type: 'give_back', seq: 1, reason: 'close', by: null, import: 'none', count: 0 });
    expect(giveBackReasonLabel('tui_exit')).toBe('the terminal program exited');
    expect(giveBackReasonLabel('no_browser')).toBe('no browser tab was open for a long time');
    expect(giveBackReasonLabel('other')).toBe('other');
  });
});
