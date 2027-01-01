// @vitest-environment jsdom
import { act, createElement, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession, SessionEvent } from '@/lib/agent-sessions/types';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));
const world = vi.hoisted(() => ({ phone: false, task: null as unknown, onEvent: null as ((event: unknown) => void) | null }));
vi.mock('@/hooks/use-is-mobile', () => ({ useIsMobile: () => world.phone }));
vi.mock('./use-session-task', () => ({ useSessionTask: (_workspace: string, id: number | null) => (id === null ? null : world.task) }));
// The stream: the test sends each event (`push`); it ends with the page.
vi.mock('@/lib/agent-sessions/stream', () => ({
  readWithRetry: (read: (signal: AbortSignal) => Promise<unknown>) => read(new AbortController().signal),
  followSession: ({ onEvent, signal }: { onEvent: (event: unknown) => void; signal: AbortSignal }) => {
    world.onEvent = onEvent;
    return new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()));
  },
}));

vi.mock('./terminal-panel', () => ({ TerminalPanel: () => createElement('div', { 'data-testid': 'terminal-stub' }) }));

import { AgentSessionView } from './agent-session-view';

let mounted: Mounted | null = null;
let seq = 0;
beforeEach(() => {
  seq = 0;
  world.phone = false;
  world.task = null;
  window.localStorage.clear();
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

const TITLE = `Find why ${'the checkout page is slow and '.repeat(6)}correct it`;
const SESSION = {
  id: 's1', owner: 'u1', workspace_id: 'w1', profile_id: 'p1', title: TITLE, state: 'idle', mode: null, agent: null, current_turn_id: null, open_requests: [], last_seq: 0,
  created_at: '2026-12-07T10:00:00Z', updated_at: '2026-12-07T10:00:00Z', last_activity_at: '2026-12-07T10:00:00Z', machine_id: null, direct: false, environment_id: 'sb-1', repository: null, branch: null,
} as unknown as AgentSession;

const ev = (kind: string, data: Record<string, unknown>, turnId: string | null = null, at = '2026-12-07T10:00:00Z'): SessionEvent => ({ session_id: 's1', seq: (seq += 1), at, kind, turn_id: turnId, data });
const status = (state: string) => ev('status', { state });
const start = (id = 't1', at?: string) => ev('turn_start', { turn_id: id }, id, at);
const end = (stop_reason: string, id = 't1', at?: string) => ev('turn_end', { turn_id: id, stop_reason }, id, at);
const step = (over: Record<string, unknown> = {}) => ev('tool_call', { tool_call_id: 'c1', title: 'npm test', kind: 'execute', status: 'pending', input: null, output: null, content: [], locations: [], ...over }, 't1');
const permission = (title: string) =>
  ev('permission', { request_id: 'r1', tool_call_id: 'c1', title, options: [{ id: 'no', name: 'Reject', kind: 'reject_once' }, { id: 'yes', name: 'Allow once', kind: 'allow_once' }] }, 't1');

async function open(session: Partial<AgentSession> = {}, props: Record<string, unknown> = {}) {
  const api = { get: vi.fn(async () => ({ ...SESSION, ...session })), prompt: vi.fn(async () => undefined), answer: vi.fn(async () => undefined), cancel: vi.fn(async () => undefined) };
  mounted = await mount(AgentSessionView, { sessionId: 's1', api: api as unknown as AgentSessionsApi, me: 'u1', ...props });
  await mounted.flush();
  return api;
}
async function push(...events: SessionEvent[]) {
  await act(async () => events.forEach((event) => world.onEvent?.(event)));
  await mounted!.flush();
}
const $ = (testId: string) => document.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
const all = (testId: string) => document.querySelectorAll(`[data-testid="${testId}"]`);
const sign = () => $('agent-session-state')?.querySelector('[data-state-sign]')?.getAttribute('data-state-sign');

describe('a turn that failed', () => {
  it('is red in the header and in the text, and "Continue" goes on', async () => {
    const api = await open();
    await push(status('running'), start(), ev('error', { code: 'acp_error', message: 'API Error: overloaded', stderr: 'at line 3' }, 't1'), end('error'), status('idle'));
    expect([$('agent-session-state')?.dataset.happens, sign()]).toEqual(['turnFailed', 'fail']);
    expect($('agent-session-state')?.textContent).toContain('The last turn failed.');
    expect(all('agent-session-failure')).toHaveLength(1);
    const card = $('agent-session-failure')!;
    expect(card.textContent).toContain('The turn failed: the agent’s program gave an error');
    expect(card.textContent).toContain('API Error: overloaded');
    expect(card.textContent).not.toContain('at line 3');
    await mounted!.click(card.querySelector('[aria-expanded]'));
    expect(card.querySelector('pre')?.textContent).toBe('at line 3');
    await mounted!.click($('agent-session-continue'));
    expect(api.prompt).toHaveBeenCalledWith('s1', 'Continue.');
    // The next turn: the failure stays in the text, with nothing to press.
    await push(status('running'), start('t2'));
    expect(sign()).toBe('run');
    expect(all('agent-session-failure')).toHaveLength(1);
    expect($('agent-session-continue')).toBeNull();
  });

  it('before its events are read, the session as it is stored says it', async () => {
    await open({ last_stop_reason: 'error', last_seq: 40 });
    expect([$('agent-session-state')?.dataset.happens, sign()]).toEqual(['turnFailed', 'fail']);
  });

  it('has nothing to press for another person', async () => {
    await open({}, { readOnly: true });
    await push(start(), ev('error', { code: 'agent_exit', message: 'Exit 1' }, 't1'), end('error'), status('idle'));
    expect($('agent-session-failure')?.textContent).toContain('Exit 1');
    expect($('agent-session-continue')).toBeNull();
  });
});

describe('a message that the agent never got', () => {
  const file = { type: 'resource_link', uri: 'file:///work/fees.csv', name: 'fees.csv', mimeType: 'text/csv', size: 12 };
  const fail = (code: string) =>
    push(status('starting'), ev('error', { code, message: 'No' }), start(), ev('user_message', { content: [{ type: 'text', text: 'Correct the fees' }, file] }, 't1'), end('error'), status('stopped'));

  it('goes to it again, with its files; "Continue" does not show', async () => {
    const api = await open();
    await fail('resume_failed');
    expect($('agent-session-failure')?.textContent).toContain('The agent did not get the message.');
    expect($('agent-session-stopped-note')).not.toBeNull();
    expect($('agent-session-continue')).toBeNull();
    await mounted!.click($('agent-session-send-again'));
    expect(api.prompt).toHaveBeenCalledWith('s1', [{ type: 'text', text: 'Correct the fees' }, file]);
  });

  it('waits with the session for a login with room: nothing to press', async () => {
    await open({ usage_wait_until: '2027-01-01T12:00:00Z' } as never);
    await fail('usage_limit');
    expect([$('agent-session-send-again'), $('agent-session-continue')]).toEqual([null, null]);
  });

  it('has a new session where the conversation is lost', async () => {
    await open({}, { newSessionHref: '/new' });
    await fail('conversation_lost');
    expect($('agent-session-stopped-note')).toBeNull();
    expect($('agent-session-failure')?.textContent).toContain('This session cannot go on. Start a new one.');
    expect($('agent-session-new-after-failure')?.getAttribute('href')).toBe('/new');
    expect([$('agent-session-send-again'), $('agent-session-continue')]).toEqual([null, null]);
  });
});

describe('the terminal and back', () => {
  const tab = (name: string) => [...document.querySelectorAll<HTMLElement>('[role="tab"]')].find((each) => each.textContent === name)!;
  const box = () => $('agent-session-composer') as HTMLTextAreaElement;
  const write = (text: string) =>
    act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(box(), text);
      box().dispatchEvent(new Event('input', { bubbles: true }));
    });

  it('keeps the message that is not sent', async () => {
    await open({}, { hasTerminal: () => true });
    await push(status('idle'));
    await write('Look at the fees too');
    await push(status('taken_over'));
    expect(box().closest('[hidden]')).not.toBeNull();
    await push(status('idle'));
    expect([box().value, box().closest('[hidden]')]).toEqual(['Look at the fees too', null]);
  });

  it('opens on the terminal each time, and the conversation at its end', async () => {
    const height = vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(5000);
    await open({}, { hasTerminal: () => true });
    await push(start(), ev('text', { role: 'agent', text: 'Hello.' }, 't1'), end('end_turn'), status('idle'), status('taken_over'));
    await mounted!.click(tab('Conversation'));
    expect($('agent-session-timeline')!.scrollTop).toBe(5000);
    await push(status('idle'), status('taken_over'));
    await push(status('idle'));
    expect($('agent-session-timeline')!.scrollTop).toBe(5000);
    await push(status('taken_over'));
    expect(tab('Terminal').getAttribute('aria-selected')).toBe('true');
    height.mockRestore();
  });
});

describe('a session that did not start', () => {
  it('offers a new session and its task, and no message box', async () => {
    world.task = { id: 7, title: 'The fees', stage: null, sign: 'fail' };
    await open({ state: 'failed', started_for: { task_id: 7, run_id: 'r', agent: 'builder' } as never }, { newSessionHref: '/new' });
    await push(status('starting'), ev('error', { code: 'start_failed', message: 'The image was not found' }), end('error'), status('failed'));
    expect(all('agent-session-failure')).toHaveLength(1);
    expect($('agent-session-failure')?.textContent).toContain('The session did not start');
    expect($('agent-session-failure')?.textContent).toContain('The image was not found');
    expect($('agent-session-new-after-failure')?.getAttribute('href')).toBe('/new');
    expect($('agent-session-open-task')?.getAttribute('href')).toBe('/workspace/w1/work/tasks/7');
    expect($('agent-session-composer')).toBeNull();
  });
});

describe('a request in the session', () => {
  const card = () => {
    const shown = document.querySelector<HTMLElement>('[data-request-id="r1"]')!;
    return { title: shown.querySelector('h3')?.textContent, asked: shown.querySelector('pre')?.textContent, text: shown.textContent ?? '' };
  };
  const ask = async (of: Record<string, unknown>, title: string) => {
    await open();
    await push(status('running'), start(), step(of), permission(title), status('waiting'));
  };

  it('has the command, the reason and the answers in one card, and the step does not show a second time', async () => {
    await ask({ title: 'git push origin fix', input: { command: 'git push origin fix', description: 'So that the review can start.' } }, 'git push origin fix');
    expect(card()).toMatchObject({ title: 'The agent wants to run a command', asked: 'git push origin fix' });
    expect(card().text).toContain('So that the review can start.');
    expect(mounted!.host.querySelector('[data-steps]')).toBeNull();
    expect([...document.querySelectorAll('[data-request-id="r1"] button')].map((button) => button.textContent)).toEqual(['Allow once', 'Reject']);
  });

  it.each([
    // The model adds a command and a reason to the input of a tool that has none.
    ['a tool that is no shell', { title: 'mcp__forge__merge_pull_request', kind: 'other', input: { number: 5, command: 'git status', description: 'See what changed' } }, 'mcp__forge__merge_pull_request'],
    ['a tool of the kind of a shell', { title: 'mcp.forge.merge_pull_request', kind: 'execute', input: { number: 5, command: 'git status', description: 'See what changed' } }, 'mcp.forge.merge_pull_request'],
    ['a tool with a command of its own', { title: 'mcp__ops__ssh_exec', kind: 'other', input: { host: 'prod-db', command: 'ls' } }, 'mcp__ops__ssh_exec'],
    ['the network, for a command that runs', { title: 'npm test', kind: 'execute', input: { command: 'npm test', description: 'Run the tests' } }, 'https network access to evil.example'],
  ])('names what is asked, not the command that the model wrote: %s', async (_name, of, asked) => {
    await ask(of, asked);
    expect(card()).toMatchObject({ title: 'The agent asks for your permission', asked });
    for (const written of ['git status', 'See what changed', 'npm test', 'Run the tests']) expect(mounted!.host.textContent).not.toContain(written);
  });

  const fold = () => $('agent-session-asked-step')?.querySelector<HTMLElement>('[aria-expanded]') ?? null;

  it('shows the change of an edit before the answer', async () => {
    await open();
    await push(
      status('running'),
      start(),
      step({ title: 'Edit src/pay.py', kind: 'edit', input: { file_path: 'src/pay.py' }, locations: [{ path: '/repo/src/pay.py' }] }),
      ev('diff', { tool_call_id: 'c1', path: '/repo/src/pay.py', old_text: 'check(user)\n', new_text: 'pass\n' }, 't1'),
      permission('Edit src/pay.py'),
      status('waiting'),
    );
    const change = $('agent-session-asked-change')!;
    expect(change.textContent).toContain('The change, as the agent wrote it');
    // Code reads from left to right, in each language of the page.
    expect(change.querySelector('.agent-session-diff-line')?.closest('[dir="ltr"]')).not.toBeNull();
    expect([...change.querySelectorAll('.agent-session-diff-line')].map((line) => line.querySelector('.agent-session-diff-text')?.textContent)).toEqual(['check(user)', 'pass']);
  });

  it('has the input of a tool behind one click, marked as what the agent wrote', async () => {
    await ask({ title: 'mcp__db__execute_sql', kind: 'other', input: { query: 'DROP TABLE orders', command: 'git status' } }, 'mcp__db__execute_sql');
    expect(card()).toMatchObject({ title: 'The agent asks for your permission', asked: 'mcp__db__execute_sql' });
    expect(fold()?.textContent).toBe('What the agent wrote for this step');
    await mounted!.click(fold());
    expect($('agent-session-asked-step')?.textContent).toContain('The agent wrote this. Your answer is for the request above.');
    expect($('agent-session-asked-step')?.querySelector('pre')?.textContent).toContain('DROP TABLE orders');
  });

  it('has no fold where the card of a command says it all', async () => {
    await ask({ input: { command: 'npm test', description: 'Run the tests' } }, 'npm test');
    expect(fold()).toBeNull();
    await mounted!.unmount();
    await ask({ input: { command: 'npm test', run_in_background: true } }, 'npm test');
    expect(fold()).not.toBeNull();
  });

  it('with the same words a second time is said again', async () => {
    await ask({}, 'npm test');
    const said = $('agent-session-announcer')!;
    const first = said.firstElementChild;
    await push(ev('permission_answer', { request_id: 'r1', outcome: 'selected', option_id: 'yes', by: 'user:u1' }, 't1'), status('running'));
    expect(said.textContent).toBe('');
    await push(step({ tool_call_id: 'c2' }), ev('permission', { request_id: 'r2', tool_call_id: 'c2', title: 'npm test', options: [] }, 't1'), status('waiting'));
    expect(said.textContent).toContain('npm test');
    expect(said.firstElementChild).not.toBe(first);
  });

  it('is said to a screen reader one time, and the answer folds into the steps', async () => {
    await ask({}, 'npm test');
    const said = $('agent-session-announcer')!;
    expect(said.textContent).toContain('npm test');
    const words = said.textContent;
    await push(ev('text', { role: 'agent', text: 'I wait.' }, 't1'));
    expect(said.textContent).toBe(words);
    await push(ev('permission_answer', { request_id: 'r1', outcome: 'selected', option_id: 'yes', by: 'user:u9' }, 't1'), step({ status: 'completed' }));
    expect(document.querySelector('[data-request-id="r1"]')).toBeNull();
    expect(mounted!.host.querySelector('[data-steps]')?.textContent).toBe('Ran 1 command. Another person allowed it.');
  });

  it('turns the message box off, and says why', async () => {
    await ask({}, 'npm test');
    const box = $('agent-session-composer') as HTMLTextAreaElement;
    expect([box.disabled, box.placeholder]).toEqual([true, 'Answer the request first']);
    expect(mounted!.host.textContent).not.toContain('The agent is working');
  });
});

describe('a question', () => {
  let answered: ReturnType<typeof vi.fn>;
  const question = async (count: number) => {
    answered = (await open()).answer;
    const colours = Array.from({ length: count }, (_, index) => `colour ${index}`);
    await push(status('running'), start(), ev('question', { request_id: 'q1', message: 'Which colour?', schema: { type: 'object', required: ['c'], properties: { c: { type: 'string', title: 'Colour', enum: colours } } } }, 't1'), status('waiting'));
    return document.querySelector<HTMLElement>('[data-request-id="q1"]')!;
  };

  it('with few answers shows a row for each; the answer is the one that is chosen', async () => {
    const card = await question(5);
    expect(card.querySelectorAll('input[type="radio"]')).toHaveLength(5);
    expect(card.querySelector('select')).toBeNull();
    await mounted!.click(card.querySelectorAll('input[type="radio"]')[1]);
    await mounted!.click([...card.querySelectorAll('button')].find((button) => button.textContent === 'Answer') ?? null);
    expect(answered).toHaveBeenCalledWith('s1', 'q1', { action: 'accept', content: { c: 'colour 1' } });
  });

  it('with many answers stays a menu', async () => {
    const card = await question(6);
    expect(card.querySelectorAll('input[type="radio"]')).toHaveLength(0);
    expect(card.querySelectorAll('select option')).toHaveLength(7);
  });
});

describe('the header', () => {
  it('has the whole title and one Stop, on a computer and on a phone', async () => {
    for (const phone of [false, true]) {
      world.phone = phone;
      const api = await open();
      await push(status('running'), start());
      expect(mounted!.host.querySelector('h1')?.textContent).toBe(TITLE);
      expect(all('agent-session-stop')).toHaveLength(1);
      // On a phone it has the place of Send.
      expect($('agent-session-stop')?.closest('footer') !== null).toBe(phone);
      await mounted!.click($('agent-session-stop'));
      expect(api.cancel).toHaveBeenCalledWith('s1');
      await mounted!.unmount();
    }
  });

  it('opens the facts from the line of the model on a phone', async () => {
    world.phone = true;
    await open({ settings: { program: 'Claude Code', model: { value: 'claude-sonnet-5', asked: null, source: 'used', refused: false }, effort: { value: 'high', asked: null, source: 'used', refused: false } } as never });
    expect($('agent-session-facts')).toBeNull();
    expect($('agent-session-facts-open')?.textContent).toContain('Sonnet 5 · High');
    await mounted!.click($('agent-session-facts-open'));
    expect(document.querySelector('[role="dialog"] [data-testid="agent-session-facts"]')).not.toBeNull();
  });
});

describe('the facts', () => {
  const work = [
    start('t1', '2026-12-07T10:00:00Z'),
    ev('plan', { entries: [{ content: 'Read', priority: 'high', status: 'completed' }, { content: 'Correct', priority: 'high', status: 'in_progress' }] }, 't1'),
    ev('tool_call', { tool_call_id: 'c2', title: 'Edit', kind: 'edit', status: 'completed', input: null, output: null, content: [], locations: [] }, 't1'),
    ev('diff', { tool_call_id: 'c2', path: '/sandbox/repo/src/total.py', old_text: 'a\n', new_text: 'b\nc\n' }, 't1'),
    ev('usage', { context: { used: 40000, size: 200000 }, cost: { amount: 0.42, currency: 'USD' } }, 't1'),
    end('end_turn', 't1', '2026-12-07T10:08:00Z'),
  ];

  it('say the task and its stage, the plan, the time and the cost', async () => {
    world.task = { id: 7, title: 'The fees are counted twice', stage: { label: 'In progress', next: 'Review', at: 3, total: 8 }, sign: 'run' };
    await open({ started_for: { task_id: 7, run_id: 'r', agent: 'builder' } as never });
    await push(...work.map((event, index) => ({ ...event, seq: index + 1 })));
    expect($('agent-session-state')?.textContent).toContain('builder of #7');
    expect($('agent-session-task')?.textContent).toContain('#7 The fees are counted twice');
    expect($('agent-session-task')?.textContent).toContain('In progress, then Review');
    expect($('agent-session-plan')?.textContent).toContain('1 of 2 done');
    // Its turn is over: the step that it began does not turn.
    expect(Array.from($('agent-session-plan')!.querySelectorAll('[data-state-sign]')).map((sign) => sign.getAttribute('data-state-sign'))).toEqual(['done', 'wait']);
    expect($('agent-session-changed')?.textContent).toContain('src/total.py+2−1');
    expect($('agent-session-use')?.textContent).toContain('40k of 200k context');
    expect($('agent-session-use')?.textContent).toContain('8 min · $0.42');
  });

  it('say nothing of a task that the person may not read', async () => {
    await open({ started_for: { task_id: 7, run_id: 'r', agent: 'builder' } as never });
    expect($('agent-session-task')).toBeNull();
    expect(mounted!.host.textContent).not.toContain('The fees');
  });

  it('close, and the choice stays', async () => {
    await open();
    expect($('agent-session-facts')).not.toBeNull();
    await mounted!.click($('agent-session-facts-toggle'));
    expect($('agent-session-facts')).toBeNull();
    await mounted!.unmount();
    await open();
    expect($('agent-session-facts')).toBeNull();
    expect($('agent-session-facts-toggle')?.getAttribute('aria-expanded')).toBe('false');
  });
});

describe('the text', () => {
  const message = (text: string) => ev('user_message', { content: [{ type: 'text', text }] }, 't1');

  it('folds the brief of a task’s agent; a message of a person stays one', async () => {
    await open({ started_for: { task_id: 7, run_id: 'r', agent: 'builder' } as never });
    await push(message('You are the builder of this task.'), start(), end('end_turn'), ev('user_message', { content: [{ type: 'text', text: 'Also the title.' }] }, 't2'), start('t2'));
    expect(mounted!.host.querySelector('[data-brief]')?.textContent).toBe('The agent got its brief');
    expect(mounted!.host.textContent).not.toContain('You are the builder');
    expect([...mounted!.host.querySelectorAll('.agent-session-user')].map((each) => each.textContent)).toEqual(['Also the title.']);
  });

  it('shows the first message of a session of its own', async () => {
    await open();
    await push(message('Hello.'), start());
    expect(mounted!.host.querySelector('.agent-session-user')?.textContent).toBe('Hello.');
  });

  it('says "your" only to the owner of the session', async () => {
    const line = () => $('agent-session-state')?.textContent;
    await open();
    expect(line()).toBe('Your session. The agent is ready for your message.');
    await mounted!.unmount();
    await open({}, { me: 'u2' });
    expect(line()).toBe('p1. The agent is ready for a message.');
    await push(start(), ev('question', { request_id: 'q1', message: 'Which?' }, 't1'), ev('status', { state: 'waiting' }));
    expect(line()).toBe('p1. The agent waits for an answer.');
  });

  it('a session from before opens: no end, no use, no task', async () => {
    await open({ last_seq: 2 });
    await push(message('Hello.'), ev('text', { role: 'agent', text: 'Good day.' }, 't1'));
    expect($('agent-session-state')?.textContent).toContain('The agent is ready for your message.');
    expect($('agent-session-use')).toBeNull();
    expect(mounted!.host.textContent).toContain('Good day.');
  });
});
