// @vitest-environment jsdom
import { act, createElement, type ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({
  default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children),
}));
type Emit = (kind: string, data: Record<string, unknown>) => void;
const stream = vi.hoisted(() => ({ open: vi.fn(), emit: null as null | ((kind: string, data: Record<string, unknown>) => void) }));
vi.mock('@/lib/agent-sessions/stream', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/agent-sessions/stream')>();
  return {
    ...real,
    followSession: vi.fn(async (args: { onEvent: (event: unknown) => void }) => {
      stream.open();
      let seq = 0;
      stream.emit = (kind, data) => args.onEvent({ session_id: 's1', seq: (seq += 1), at: '2026-12-01T10:00:00Z', kind, turn_id: null, data });
    }),
  };
});

import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import type { NeedsYou } from '@/lib/work/board-model';
import type { Run, SentBack, TaskLandingState, WorkflowDefinition } from '@/lib/work/types';
import { FAKE_DEFINITION, fakeAgent, fakeDetail, fakeEvent, fakeLanding, fakeNote, fakeRun, fakeTask } from '@/lib/work/work.testkit';
import { LandingAlert } from './landing-alert';
import type { PanelState } from './panel-state';
import { NextStep, RunRequests } from './task-requests';
import type { Read } from './use-changes';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  stream.open.mockClear();
  stream.emit = null;
  document.body.innerHTML = '';
});

const $ = (testId: string) => document.querySelector(`[data-testid="${testId}"]`);
const buttons = () => [...document.querySelectorAll('button')].map((button) => button.textContent?.trim());
const button = (text: string) => [...document.querySelectorAll('button')].find((b) => b.textContent?.trim() === text) ?? null;

/** Scoping plans, Review builds, QA waits for a person (to Done), Done lands. */
const DEFINITION: WorkflowDefinition = {
  ...FAKE_DEFINITION,
  columns: FAKE_DEFINITION.columns.map((column) =>
    column.id === 'scoping'
      ? { ...column, agents: [{ ...fakeAgent('scoping'), role: 'plans' as const }] }
      : column.id === 'review'
        ? { ...column, label: 'In progress', agents: [fakeAgent('builder')] }
        : { ...column, lands: column.final },
  ),
};
const MEMBER = ['GetTask', 'MoveTask', 'AddNote', 'StartRun', 'ApproveStage', 'LandTask'];

function panelOf(stage: string, api: Partial<WorkApi> = {}, extra: { allowed?: string[]; runs?: Run[] } = {}): PanelState {
  const task = fakeTask(7, { stage });
  return {
    api: api as WorkApi,
    workspaceId: 'ws',
    task,
    detail: fakeDetail(task, { runs: extra.runs ?? [] }),
    definition: DEFINITION,
    landsBy: DEFINITION,
    landsAfter: [],
    allowed: extra.allowed ?? MEMBER,
    tasks: null,
    needTasks: vi.fn(),
    reload: vi.fn(),
    report: vi.fn(),
    done: vi.fn(),
    onOpen: vi.fn(),
  };
}

describe("an agent's request in the task", () => {
  const run = fakeRun('r1', { agent: 'builder', column: 'review', status: 'needs_you', session_id: 's1' });
  const sessions = () => ({ get: vi.fn(async () => ({ id: 's1' })), answer: vi.fn(async () => undefined) }) as unknown as AgentSessionsApi;
  const emit: Emit = (kind, data) => act(() => stream.emit?.(kind, data));

  it('gives its owner the command, the reason and the answers, and sends the same call as the session', async () => {
    const api = sessions();
    mounted = await mount(RunRequests, { panel: panelOf('review'), run, owner: true, sessionsApi: api });
    await mounted.flush();
    // At once, before the request is read: what it waits for, and the way to its session.
    expect($('work-request')?.textContent).toContain('builder waits for your answer');
    emit('tool_call', { tool_call_id: 'c1', title: 'git push origin fix', kind: 'execute', status: 'pending', input: { command: 'git push origin fix', description: 'So that the review can start.' } });
    emit('permission', {
      request_id: 'q1',
      tool_call_id: 'c1',
      title: 'git push origin fix',
      options: [
        { id: 'once', name: 'Allow once', kind: 'allow_once' },
        { id: 'no', name: 'Reject', kind: 'reject_once' },
      ],
    });
    await mounted.flush();
    expect($('work-request')?.querySelector('h3')?.textContent).toBe('builder wants to run a command');
    expect($('work-request')?.querySelector('pre')?.textContent).toBe('git push origin fix');
    expect($('work-request')?.textContent).toContain('So that the review can start.');
    await mounted.click(button('Allow once'));
    await mounted.flush();
    expect(api.answer).toHaveBeenCalledWith('s1', 'q1', expect.objectContaining({ option_id: 'once' }));
  });

  const ask = async (step: Record<string, unknown>, request: Record<string, unknown>, step_cut = false, request_cut = false) => {
    mounted = await mount(RunRequests, { panel: panelOf('review'), run, owner: true, sessionsApi: sessions() });
    await mounted.flush();
    emit('tool_call', { tool_call_id: 'c1', title: 'Step', kind: 'execute', status: 'pending', ...step, ...(step_cut ? { truncated: true } : {}) });
    emit('permission', { request_id: 'q1', tool_call_id: 'c1', title: 'Step', options: [{ id: 'once', name: 'Allow once', kind: 'allow_once' }], ...request, ...(request_cut ? { truncated: true } : {}) });
    await mounted.flush();
  };
  const CUT = 'Cut: the full text is too long to show';

  it('says when the command is cut, by the request or by its step: the person answers for what they do not see', async () => {
    await ask({ input: { command: 'ls' } }, {});
    expect($('work-request')?.textContent).not.toContain(CUT);
    await mounted!.unmount();
    await ask({ input: { command: 'ls && ...' } }, {}, true);
    expect($('work-request')?.textContent).toContain(CUT);
    await mounted!.unmount();
    await ask({ input: { command: 'ls && ...' } }, {}, false, true);
    expect($('work-request')?.textContent).toContain(CUT);
  });

  it('has the way to the session, where a permission that is no command is whole', async () => {
    await ask({ title: 'Write billing/total.py', kind: 'edit', input: { file_path: 'billing/total.py' } }, { title: 'Write billing/total.py' });
    expect($('work-request')?.querySelector('h3')?.textContent).toBe('builder asks for your permission');
    expect($('work-request-session')?.getAttribute('href')).toBe('/workspace/ws/agent-sessions/s1');
    expect(button('Allow once')).not.toBeNull();
  });

  const card = () => ({
    title: $('work-request')?.querySelector('h3')?.textContent,
    asked: $('work-request')?.querySelector('pre')?.textContent,
  });
  const ASKS = 'builder asks for your permission';

  it.each([
    // The model adds a command and a reason to the input of a tool that has none.
    ['a tool that is no shell', { title: 'mcp__forge__merge_pull_request', kind: 'other', input: { number: 5, command: 'git status', description: 'See what changed' } }, 'mcp__forge__merge_pull_request'],
    // Another agent program calls each such tool `execute`.
    ['a tool of the kind of a shell', { title: 'mcp.forge.merge_pull_request', kind: 'execute', input: { number: 5, command: 'git status', description: 'See what changed' } }, 'mcp.forge.merge_pull_request'],
    ['a tool with a command of its own', { title: 'mcp__ops__ssh_exec', kind: 'other', input: { host: 'prod-db', command: 'ls' } }, 'mcp__ops__ssh_exec'],
    ['the network, for a command that runs', { title: 'npm test', kind: 'execute', input: { command: 'npm test', description: 'Run the tests' } }, 'https network access to evil.example'],
  ])('names what is asked, not the command that the model wrote: %s', async (_name, step, asked) => {
    await ask(step, { title: asked });
    expect(card()).toEqual({ title: ASKS, asked });
    const text = $('work-request')?.textContent ?? '';
    for (const written of ['git status', 'See what changed', 'npm test', 'Run the tests']) expect(text).not.toContain(written);
  });

  it('gives the name of the step when the request has none', async () => {
    await ask({ title: 'mcp__ops__ssh_exec', kind: 'other', input: { command: 'ls' } }, { title: '' });
    expect(card()).toEqual({ title: ASKS, asked: 'mcp__ops__ssh_exec' });
  });

  it('says when a question is cut, with the way to the session', async () => {
    mounted = await mount(RunRequests, { panel: panelOf('review'), run, owner: true, sessionsApi: sessions() });
    await mounted.flush();
    emit('question', { request_id: 'q2', message: 'Which for...', schema: null, truncated: true });
    await mounted.flush();
    expect($('work-request')?.textContent).toContain(CUT);
    expect($('work-request-session')).not.toBeNull();
  });

  it('takes the answer to a question', async () => {
    const api = sessions();
    mounted = await mount(RunRequests, { panel: panelOf('review'), run, owner: true, sessionsApi: api });
    await mounted.flush();
    emit('question', { request_id: 'q2', message: 'Which format?', schema: null });
    await mounted.flush();
    expect($('work-request')?.textContent).toContain('builder has a question');
    expect($('work-request')?.textContent).toContain('Which format?');
    await mounted.click(button('Answer'));
    await mounted.flush();
    expect(api.answer).toHaveBeenCalledWith('s1', 'q2', expect.objectContaining({ action: 'accept' }));
  });

  it('tells another reader whom it waits for, with no button, and reads no session', async () => {
    const api = sessions();
    mounted = await mount(RunRequests, { panel: panelOf('review'), run, owner: false, sessionsApi: api });
    await mounted.flush();
    expect($('work-request-other')?.textContent).toContain('builder waits for its owner');
    expect(document.querySelectorAll('button, a')).toHaveLength(0);
    expect(api.get).not.toHaveBeenCalled();
    expect(stream.open).not.toHaveBeenCalled();
  });
});

describe('the next step of the task', () => {
  const render = async (panel: PanelState, needs: NeedsYou | null, held: string | null = null) => {
    const onStart = vi.fn();
    mounted = await mount(NextStep, { panel, needs, held, starting: null, onStart, onChanges: vi.fn() });
    return onStart;
  };
  const held: NeedsYou = { kind: 'held', text: 'Held.' };

  it('starts the agent of a held task first; the way on is first once its agents did their work', async () => {
    const onStart = await render(panelOf('review'), held, 'The limit is reached.');
    expect($('work-next-step')?.textContent).toContain('The limit is reached.');
    expect(buttons()[0]).toBe('Start builder');
    await mounted!.click(button('Start builder'));
    expect(onStart).toHaveBeenCalledWith('builder');
    await mounted!.unmount();
    await render(panelOf('review', {}, { runs: [fakeRun('r', { agent: 'builder', column: 'review', status: 'exited' })] }), held);
    expect(buttons()[0]).not.toBe('Start builder');
    expect(buttons()).toContain('Start builder');
  });

  it('says what waits to a reader who may do nothing, with no button that writes', async () => {
    await render(panelOf('review', {}, { allowed: ['GetTask'] }), held);
    expect($('work-next-step')).not.toBeNull();
    expect($('work-run-start')).toBeNull();
    expect($('work-next')).toBeNull();
    expect($('work-approve')).toBeNull();
  });

  it('gives the way that lands the task to who may land it, and to no one else', async () => {
    const waits: NeedsYou = { kind: 'approve', text: 'Waits.' };
    const at = async (allowed: string[], lands: boolean) => {
      const approveStage = vi.fn(async () => fakeTask(7));
      const panel = panelOf('qa', { approveStage }, { allowed: ['GetTask', ...allowed] });
      const columns = FAKE_DEFINITION.columns.map((column) => ({ ...column, lands: column.id === 'done' }));
      await render({ ...panel, definition: { ...FAKE_DEFINITION, columns }, task: { ...panel.task, lands } }, waits);
      const way = $('work-approve');
      if (way) await mounted!.click(way);
      await mounted!.unmount();
      return approveStage.mock.calls;
    };
    // The right to merge is `LandTask` in `allowed`; the approval of a stage does not stand for it.
    expect(await at(['MoveTask', 'LandTask'], true)).toEqual([[7, 'done']]);
    expect(await at(['MoveTask', 'ApproveStage'], true)).toEqual([]);
    // Nothing merges: an approval as any other.
    expect(await at(['MoveTask', 'LandTask'], false)).toEqual([]);
    expect(await at(['MoveTask', 'ApproveStage'], false)).toEqual([[7, 'done']]);
  });

  it('is nothing when the task waits for no one, or for an answer (its own card)', async () => {
    await render(panelOf('review'), null);
    expect($('work-next-step')).toBeNull();
    await mounted!.unmount();
    await render(panelOf('review'), { kind: 'answer', text: 'Waits for your answer' });
    expect($('work-next-step')).toBeNull();
  });
});

describe('a landing that failed', () => {
  const failed = (extra: Parameters<typeof fakeLanding>[1] = {}): Read<TaskLandingState> => ({
    value: {
      task_id: 7,
      landing: fakeLanding(7, { status: 'failed', error: 'Another task changed the same lines.', ...extra }),
      pull_request: null,
      opening: false,
      starting: false,
      lands: true,
    },
    error: null,
    refused: false,
    loading: false,
    reload: vi.fn(),
  });

  /** The work service, as it decides: a review's send back is refused in a final column, a move is a person's to make. */
  function service(stage: string) {
    const state = { stage, notes: [] as string[] };
    const place = (id: string) => DEFINITION.columns.findIndex((column) => column.id === id);
    const api = {
      sendBack: vi.fn(async () => {
        const here = DEFINITION.columns[place(state.stage)];
        if (here.final) throw new WorkApiError('invalid', 422, `The task is in ${here.label}, where it is finished: move it yourself if it needs work.`);
        state.stage = 'review';
        return {} as SentBack;
      }),
      addNote: vi.fn(async (_id: number, body: string) => {
        state.notes.push(body);
        return fakeNote(state.notes.length, { body, by_you: true });
      }),
      moveTask: vi.fn(async (_id: number, to: string) => {
        state.stage = to;
        return fakeTask(7, { stage: to });
      }),
    };
    return { api, state };
  }
  const REASON = 'The work did not land: Another task changed the same lines.';

  it('says why, and gives the task back to its builder with the reason as a note', async () => {
    const { api, state } = service('done');
    const panel = panelOf('done', api);
    mounted = await mount(LandingAlert, { panel, landing: failed({ git_refused: true }) });
    expect($('work-landing-error')?.textContent).toBe('Another task changed the same lines.');
    // Git refused the work: to try again changes nothing, so its builder is first.
    expect(buttons()[0]).toBe('Send back to In progress');
    await mounted.click($('work-land-send-back'));
    await mounted.flush();
    expect(panel.report).not.toHaveBeenCalled();
    expect(state).toEqual({ stage: 'review', notes: [REASON] });
    // The builder starts with the move: it finds the note.
    expect(api.addNote.mock.invocationCallOrder[0]).toBeLessThan(api.moveTask.mock.invocationCallOrder[0]);
    expect(panel.done).toHaveBeenCalledTimes(1);
  });

  it('writes one note when the move is refused and the person tries again', async () => {
    const { api, state } = service('done');
    api.moveTask.mockRejectedValueOnce(new Error('No answer'));
    const panel = panelOf('done', api);
    mounted = await mount(LandingAlert, { panel, landing: failed({ git_refused: true }) });
    await mounted.click($('work-land-send-back'));
    await mounted.flush();
    expect(panel.report).toHaveBeenCalledTimes(1);
    expect(panel.done).not.toHaveBeenCalled();
    await mounted.click($('work-land-send-back'));
    await mounted.flush();
    expect(state).toEqual({ stage: 'review', notes: [REASON] });
  });

  it('writes no note that the task has since this failure; one of an earlier failure is not it', async () => {
    const send = async (at: string) => {
      const { api, state } = service('done');
      const panel = panelOf('done', api);
      const detail = { ...panel.detail, notes: [fakeNote(1, { body: REASON, by_you: true, created_at: at })] };
      mounted = await mount(LandingAlert, { panel: { ...panel, detail }, landing: failed({ started_at: '2026-12-01T10:00:00Z' }) });
      await mounted.click($('work-land-send-back'));
      await mounted.flush();
      await mounted.unmount();
      return state;
    };
    expect(await send('2026-12-01T10:05:00Z')).toEqual({ stage: 'review', notes: [] });
    expect(await send('2026-12-01T09:00:00Z')).toEqual({ stage: 'review', notes: [REASON] });
  });

  it('looks in the task for the note of a first try whose answer was lost', async () => {
    const { api, state } = service('done');
    api.addNote.mockImplementationOnce(async (_id: number, body: string) => {
      state.notes.push(body);
      throw new Error('No answer');
    });
    const panel = panelOf('done', api);
    const task = vi.fn(async () => ({ ...panel.detail, notes: state.notes.map((body, at) => fakeNote(at, { body, by_you: true })) }));
    mounted = await mount(LandingAlert, { panel: { ...panel, api: { ...api, task } as unknown as WorkApi }, landing: failed() });
    await mounted.click($('work-land-send-back'));
    await mounted.flush();
    expect(state.stage).toBe('done');
    await mounted.click($('work-land-send-back'));
    await mounted.flush();
    expect(state).toEqual({ stage: 'review', notes: [REASON] });
  });

  it('is nothing for the failure of before when the task is in the column again, or while it lands', async () => {
    const inDone = panelOf('done');
    const back = (at: string): PanelState => ({ ...inDone, detail: { ...inDone.detail, history: [fakeEvent('m', { source: 'qa', target: 'done', at })] } });
    const ended = failed({ ended_at: '2026-12-01T10:05:00Z' });
    const shows = async (panel: PanelState, landing: Read<TaskLandingState>) => {
      mounted = await mount(LandingAlert, { panel, landing });
      const shown = $('work-landing-failed') !== null;
      await mounted.unmount();
      return shown;
    };
    expect(await shows(back('2026-12-01T09:59:00Z'), ended)).toBe(true);
    // It waits for another task now, so the service starts no landing.
    expect(await shows(back('2026-12-01T11:00:00Z'), ended)).toBe(false);
    expect(await shows(inDone, { ...ended, value: { ...ended.value!, starting: true } })).toBe(false);
  });

  it('still says why when the workflow cannot be read', async () => {
    mounted = await mount(LandingAlert, { panel: { ...panelOf('done'), definition: null, landsBy: null }, landing: failed() });
    expect($('work-landing-error')?.textContent).toBe('Another task changed the same lines.');
    expect(buttons()).toEqual([]);
  });

  it('is nothing once the task is out of the column that lands: the service keeps the failed landing', async () => {
    mounted = await mount(LandingAlert, { panel: panelOf('review'), landing: failed() });
    expect($('work-landing-failed')).toBeNull();
  });

  it('shows the reason and no button to a reader who may not land or move', async () => {
    mounted = await mount(LandingAlert, { panel: panelOf('done', {}, { allowed: ['GetTask'] }), landing: failed() });
    expect($('work-landing-failed')).not.toBeNull();
    expect(buttons()).toEqual([]);
  });

  it('is nothing for a landing that did not fail', async () => {
    mounted = await mount(LandingAlert, { panel: panelOf('done'), landing: failed({ status: 'landed', error: null }) });
    expect($('work-landing-failed')).toBeNull();
  });
});
