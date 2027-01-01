// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { registerTestCatalog } from '@/i18n/testing';
import { emptyView, reduceEvents, type SessionView } from './reducer';
import { askingSteps, blocksOf, changedFiles, summaryOf, testCount } from './steps';
import type { SessionEvent } from './types';

registerTestCatalog();

let seq = 0;
const ev = (kind: string, data: Record<string, unknown>, turn_id: string | null = 't1'): SessionEvent => ({ session_id: 's1', seq: (seq += 1), at: '2026-12-07T10:00:00Z', kind, turn_id, data });
const tool = (id: string, kind: string, over: Record<string, unknown> = {}) =>
  ev('tool_call', { tool_call_id: id, title: id, kind, status: 'completed', input: null, output: null, content: [], locations: [], ...over });
const text = (words: string, role = 'agent') => ev('text', { role, text: words });
const ask = (id: string, step: string) =>
  ev('permission', { request_id: id, tool_call_id: step, title: step, options: [{ id: 'yes', name: 'Allow once', kind: 'allow_once' }, { id: 'no', name: 'Reject', kind: 'reject_once' }] });
const answer = (id: string, option: string) => ev('permission_answer', { request_id: id, outcome: 'selected', option_id: option, by: 'user:u1' });

const viewOf = (...events: SessionEvent[]): SessionView =>
  reduceEvents(emptyView(), [ev('turn_start', { turn_id: 't1' }), ...events].map((each, index) => ({ ...each, seq: index + 1 })));
const blocks = (view: SessionView) => blocksOf(view.turns[0], view, askingSteps(view)).map((block) => (block.type === 'steps' ? block.items.map((item) => item.type) : block.item.type));
const summary = (...events: SessionEvent[]) => {
  const view = viewOf(...events);
  return summaryOf(view.turns[0].items, view);
};

describe('the steps between two texts', () => {
  it('are one part of the page, with the thinking and the plan that stand among them', () => {
    const view = viewOf(text('I look.'), text('Where is it?', 'thought'), tool('a', 'read'), ev('plan', { entries: [] }), tool('b', 'execute'), text('Found.'), tool('c', 'edit'));
    expect(blocks(view)).toEqual(['text', ['text', 'tool', 'plan', 'tool'], 'text', ['tool']]);
  });

  it('leave thinking with no step beside it on its own', () => {
    expect(blocks(viewOf(text('Hm.', 'thought'), text('Hello.')))).toEqual(['text', 'text']);
  });

  it('do not say a second time what an open request asks; once it is answered, they do', () => {
    const open = [tool('a', 'read'), tool('push', 'execute', { status: 'pending' }), ask('r1', 'push')];
    expect(blocks(viewOf(...open))).toEqual([['tool']]);
    expect(blocks(viewOf(...open, answer('r1', 'yes')))).toEqual([['tool', 'tool', 'request']]);
  });
});

describe('the sentence of the steps', () => {
  it('counts each file one time, and each command', () => {
    const at = (path: string) => ({ locations: [{ path }] });
    expect(summary(tool('a', 'read', at('x.py')), tool('b', 'read', at('x.py')), tool('c', 'read', at('y.py')), tool('d', 'edit', at('x.py')), tool('e', 'execute'), tool('f', 'mcp')).sentence).toBe(
      'Read 2 files, changed 1 file, ran 1 command, used 1 tool.',
    );
  });

  it('counts what failed, but not what a person rejected', () => {
    const { failed, sentence, answered } = summary(tool('a', 'execute', { status: 'failed' }), tool('push', 'execute', { status: 'failed' }), ask('r1', 'push'), answer('r1', 'no'));
    expect([failed, sentence, answered.length]).toEqual([1, 'Ran 1 command.', 1]);
  });

  it('names the step at work, and does not count it as done', () => {
    const view = viewOf(tool('a', 'read'), tool('npm test', 'execute', { status: 'in_progress' }));
    const at = (live: boolean) => summaryOf(view.turns[0].items, view, live);
    expect([at(true).now?.title, at(true).sentence]).toEqual(['npm test', 'Read 1 file.']);
    // Its turn is over: it is a step as the others.
    expect([at(false).now, at(false).sentence]).toEqual([null, 'Read 1 file, ran 1 command.']);
  });
});

describe('the tests that a command counted', () => {
  const count = (output: string, kind = 'execute') => testCount(viewOf(tool('a', kind, { content: [{ type: 'text', text: output }] })).tools.a);

  it.each([
    ['pytest', '....\n===== 6 passed in 0.31s =====', { failed: 0, passed: 6 }],
    ['pytest, short', '1 failed, 5 passed in 1.20s', { failed: 1, passed: 5 }],
    ['vitest', ' Test Files  2 passed (2)\n      Tests  1 failed | 41 passed (42)\n', { failed: 1, passed: 41 }],
    ['jest', 'Tests:       2 failed, 10 passed, 12 total', { failed: 2, passed: 10 }],
    ['cargo', 'test result: ok. 3 passed; 0 failed; 0 ignored', { failed: 0, passed: 3 }],
    ['cargo, with empty parts after it', 'test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s\n\n   Doc-tests shop\n\ntest result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s', { failed: 0, passed: 3 }],
    ['pytest, with an error', '==== 3 passed, 1 error, 2 warnings in 75.20s (0:01:15) ====', { failed: 1, passed: 3 }],
    ['node', 'ℹ tests 6\nℹ pass 5\nℹ fail 1\nℹ duration_ms 120.5', { failed: 1, passed: 5 }],
    ['mocha', '  5 passing (12ms)\n  1 failing\n\n  1) the fees', { failed: 1, passed: 5 }],
    ['playwright', '  1 failed\n    [chromium] › pay.spec.ts:3:1 › pays\n  4 passed (3.2s)', { failed: 1, passed: 4 }],
    ['two programs in one command', '3 failed, 5 passed in 1.0s\n6 passed in 0.3s', { failed: 3, passed: 11 }],
    ['in colour', '\u001b[32m\u001b[1m6 passed\u001b[0m in 0.3s', { failed: 0, passed: 6 }],
  ])('%s', (_name, output, expected) => {
    expect(count(output)).toEqual(expected);
  });

  it('are not read from a text that only speaks of tests', () => {
    expect(count('The build says that 6 passed last week')).toBeNull();
    expect(count('ok\nexit 0')).toBeNull();
    expect(count('100 failed login attempts from one address')).toBeNull();
    expect(count('3 passed the gate, 1 failed')).toBeNull();
    expect(count('12 errors')).toBeNull();
    // A program that ran no test counted none.
    expect(count('test result: ok. 0 passed; 0 failed; 0 ignored')).toBeNull();
    // A file that the agent reads is no test run.
    expect(count('6 passed in 0.31s', 'read')).toBeNull();
  });

  it('a run with failed tests is said by its count, not as one more failed step', () => {
    const { failed, tests } = summary(tool('a', 'execute', { status: 'failed', output: '1 failed, 5 passed in 1.2s' }));
    expect([failed, tests]).toEqual([0, { failed: 1, passed: 5 }]);
  });
});

describe('a command that failed', () => {
  const run = (id: string, status: string, output: string) => tool(id, 'execute', { status, output });

  it('is said where its tests passed', () => {
    expect(summary(run('a', 'failed', '6 passed in 0.3s\n./deploy.sh: permission denied'))).toMatchObject({ failed: 1, tests: { failed: 0, passed: 6 } });
  });

  it('is said where the count is of a later run', () => {
    expect(summary(run('a', 'failed', '3 failed, 5 passed in 1s'), run('b', 'completed', '6 passed in 1s'))).toMatchObject({ failed: 1, tests: { failed: 0, passed: 6 } });
  });
});

describe('the files that the agent changed', () => {
  const edit = (id: string, path: string, old_text: string | null, new_text: string, status = 'completed') => [tool(id, 'edit', { status }), ev('diff', { tool_call_id: id, path, old_text, new_text })];

  it('adds up each file, and leaves out a change that failed', () => {
    const { tools } = viewOf(...edit('a', 'src/total.py', 'a\nb\n', 'a\nc\nd\n'), ...edit('b', 'src/total.py', 'x\n', 'y\n'), ...edit('c', 'new.py', null, 'one\n'), ...edit('d', 'never.py', 'a\n', 'b\n', 'failed'));
    expect(changedFiles(tools)).toEqual([
      { path: 'src/total.py', added: 3, removed: 2 },
      { path: 'new.py', added: 1, removed: 0 },
    ]);
  });

  it('counts an edit one time: the change as it was made replaces the one that was planned', () => {
    const diff = (old_text: string | null, new_text: string) => ev('diff', { tool_call_id: 'a', path: 'pay.py', old_text, new_text });
    const planned = [tool('a', 'edit', { status: 'pending' }), diff('x\n', 'y\n')];
    const made = [ev('tool_call', { tool_call_id: 'a', update: true, content: [] }), diff('before\nx\nafter\n', 'before\ny\nafter\n')];
    const count = (...events: SessionEvent[]) => changedFiles(viewOf(...events).tools);
    expect(count(...planned, ...made, ev('tool_call', { tool_call_id: 'a', update: true, status: 'completed' }))).toEqual([{ path: 'pay.py', added: 1, removed: 1 }]);
    // Two places of one file are two changes of the same content.
    expect(count(...planned, ...made, diff('p\n', 'q\n'))).toEqual([{ path: 'pay.py', added: 2, removed: 2 }]);
    // A step that failed keeps what it tried.
    expect(viewOf(...planned, ev('tool_call', { tool_call_id: 'a', update: true, status: 'failed', content: [{ type: 'text', text: 'Not found' }] })).tools.a.diffs).toHaveLength(1);
  });
});
