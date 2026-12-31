// @vitest-environment jsdom
import { act, createElement, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('next/link', () => ({
  default: ({ children, href, ...props }: Record<string, unknown> & { children?: ReactNode; href?: unknown }) =>
    createElement('a', { ...props, href: String(href) }, children),
}));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/workspace/ws/work',
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/lib/work/changes', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/work/changes')>();
  return {
    ...real,
    followChanges: vi.fn(({ signal }: { signal: AbortSignal }) => new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()))),
  };
});

import { useAuthStore, type User } from '@/stores/auth';
import { currentToasts, dismissToast } from '@/components/ui/toast';
import { followChanges } from '@/lib/work/changes';
import { WorkShortcutsProvider } from '@/components/work/work-shortcuts';
import { WorkspaceWorkProvider } from '@/components/work/workspace-work';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import { draftsKey } from '@/lib/work/task-changes';
import { CHANGES_READ_DELAY_MS } from './use-changes';
import type { Project, Round, Task, TaskDetail, TaskDiff, TaskLandingState, WorkflowDefinition } from '@/lib/work/types';
import { FAKE_DEFINITION, fakeAgent, fakeDetail, fakeNote, fakeTask, fakeWorkflow } from '@/lib/work/work.testkit';
import { TaskPanel } from './task-panel';

const PROJECT: Project = {
  id: 1,
  workspace_id: 'ws',
  name: 'Site',
  instructions: '',
  setup: '',
  use_workspace: false,
  use_organisation: false,
  workflow_id: null,
  pull_requests: true,
  issues: false,
  default_branch: null,
  version: 1,
  allowed: [],
};

/** Scoping plans, Review builds, QA opens the pull request and reviews, Done lands. */
const DEFINITION: WorkflowDefinition = {
  ...FAKE_DEFINITION,
  columns: FAKE_DEFINITION.columns.map((column) =>
    column.id === 'scoping'
      ? { ...column, agents: [{ ...fakeAgent('scoping'), role: 'plans' as const }] }
      : column.id === 'review'
        ? { ...column, label: 'In progress', agents: [fakeAgent('builder')] }
        : column.id === 'qa'
          ? { ...column, pull_request: true, agents: [{ ...fakeAgent('qa'), role: 'reviews' as const }] }
          : column.id === 'done'
            ? { ...column, lands: true }
            : column,
  ),
};

const HEAD = 'c0ffee'.padEnd(40, '0');
const REVIEWER = ['GetTask', 'AddNote', 'MoveTask', 'LandTask'];
const VIEWER = ['GetTask'];

const PATCH = ['@@ -1,3 +1,4 @@', ' one', '-two', '+TWO', '+two and a half', ' three', ''].join('\n');

function diff(extra: Partial<TaskDiff> = {}): TaskDiff {
  return {
    task_id: 7,
    files: [
      { path: 'src/a.py', old_path: null, status: 'modified', additions: 2, deletions: 1, patch: PATCH, binary: false, too_large: false },
      { path: 'logo.png', old_path: null, status: 'added', additions: 0, deletions: 0, patch: null, binary: true, too_large: false },
      { path: 'data.json', old_path: null, status: 'modified', additions: 9000, deletions: 0, patch: null, binary: false, too_large: true },
    ],
    branch: 'task-7',
    base: 'main',
    head: HEAD,
    base_commit: 'b'.repeat(40),
    since: null,
    truncated: false,
    nothing: null,
    reason: null,
    commit: null,
    ...extra,
  };
}

function landing(extra: Partial<TaskLandingState> = {}): TaskLandingState {
  return {
    task_id: 7,
    landing: null,
    pull_request: {
      task_id: 7,
      number: 12,
      url: 'https://forge.example.test/acme/app/pulls/12',
      state: 'open',
      repository: 'acme/app',
      head: 'task-7',
      base: 'main',
      head_commit: HEAD,
      mergeable: true,
      checks: [
        { name: 'test', state: 'passing', link: null },
        { name: 'lint', state: 'failing', link: 'https://ci.example.test/1' },
      ],
      reason: null,
      failed: false,
      read_at: '2026-12-01T10:00:00Z',
      updated_at: null,
      held_reason: null,
      version: 1,
    },
    opening: false,
    starting: false,
    ...extra,
  };
}

function round(number: number, extra: Partial<Round> = {}): Round {
  return {
    number,
    task_id: 7,
    author: 'you',
    at: '2026-12-01T09:00:00Z',
    source: 'qa',
    target: 'review',
    by_id: 'u2',
    by_name: 'Grace',
    by_you: false,
    head: HEAD,
    note: null,
    ...extra,
  };
}

const person = (id: string): User => ({ id, email: `${id}@example.invalid`, name: id, createdAt: new Date() });

let mounted: Mounted | null = null;

beforeEach(() => {
  useAuthStore.setState({ user: person('u1'), csrfToken: 'csrf', isAuthenticated: true });
  window.localStorage.clear();
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  window.localStorage.clear();
  for (const item of currentToasts()) dismissToast(item.id);
});

/** The change stream sends a change of the task's pull request; the tab reads its landing again. */
async function pullRequestChanged() {
  const calls = vi.mocked(followChanges).mock.calls;
  const { onChange } = calls[calls.length - 1][0];
  await act(async () => {
    onChange({ workspace: 'ws', project: 1, documents: [{ collection: 'pull_requests', id: '7' }] });
    await new Promise((resolve) => setTimeout(resolve, CHANGES_READ_DELAY_MS + 50));
  });
  for (let i = 0; i < 3; i += 1) await mounted!.flush();
}

/** A promise the test resolves when it wants. */
function later<T>() {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function tab(name: string): HTMLElement {
  const found = Array.from(document.querySelectorAll('[role="tab"]')).find((t) => t.textContent?.startsWith(name));
  if (!found) throw new Error(`no tab ${name}`);
  return found as HTMLElement;
}

function task(extra: Partial<Task> = {}): Task {
  return fakeTask(7, { title: 'Ship it', stage: 'qa', allowed: REVIEWER, ...extra });
}

function fakeApi(detail: TaskDetail, reads: { diff?: TaskDiff; landing?: TaskLandingState; rounds?: Round[] } = {}) {
  const state = { detail, diff: reads.diff ?? diff(), landing: reads.landing ?? landing(), rounds: reads.rounds ?? [] };
  const api = {
    projects: vi.fn(async () => ({ items: [PROJECT], allowed: [] })),
    workflows: vi.fn(async () => ({ items: [fakeWorkflow({ definition: DEFINITION })], allowed: [] })),
    board: vi.fn(async () => ({ tasks: [state.detail.task], allowed: {} })),
    task: vi.fn(async () => state.detail),
    changes: vi.fn(async (_id: number, since: number | null) => ({ ...state.diff, since })),
    rounds: vi.fn(async () => ({ items: state.rounds })),
    landing: vi.fn(async () => state.landing),
    sendBack: vi.fn(async () => ({
      note: fakeNote(9),
      task: { ...state.detail.task, stage: 'review', allowed: null },
      repeated: false,
    })),
    land: vi.fn(async () => ({})),
    discardLanding: vi.fn(async () => ({})),
    openPullRequest: vi.fn(async () => state.landing),
  };
  return { api, state };
}

async function render(api: Partial<WorkApi>) {
  function Tree() {
    return createElement(
      WorkShortcutsProvider,
      null,
      createElement(
        WorkspaceWorkProvider,
        { workspaceId: 'ws', enabled: true, api: api as WorkApi },
        createElement(TaskPanel, {
          taskId: 7,
          size: 'side',
          onClose: vi.fn(),
          onOpen: vi.fn(),
          sessionsApi: { get: vi.fn() } as unknown as AgentSessionsApi,
          initialTab: 'changes',
        }),
      ),
    );
  }
  mounted = await mount(Tree, {});
  for (let i = 0; i < 4; i += 1) await mounted.flush();
}

const $ = (testId: string) => document.querySelector(`[data-testid="${testId}"]`);
const $$ = (testId: string) => Array.from(document.querySelectorAll(`[data-testid="${testId}"]`));

/** The line-number button of `line` on `side`. */
function lineButton(side: 'new' | 'old', line: number): HTMLElement {
  const row = $$('work-diff-row').find((r) => r.getAttribute(side === 'new' ? 'data-new' : 'data-old') === String(line));
  const button = row?.querySelector(`[data-testid="work-diff-line-${side}"]`);
  if (!button) throw new Error(`no ${side} line ${line}`);
  return button as HTMLElement;
}

async function shiftClick(element: Element) {
  await act(async () => {
    element.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, shiftKey: true }));
  });
}

describe('TaskPanel: the Changes tab', () => {
  it('shows the files, their diffs, and binary and too large files as such', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    await render(api);
    expect(api.changes).toHaveBeenCalledWith(7, null, expect.anything());
    expect($$('work-changes-file').map((li) => li.textContent)).toEqual([
      expect.stringContaining('src/a.py'),
      expect.stringContaining('Binary'),
      expect.stringContaining('Too large'),
    ]);
    expect($$('work-diff-row')).toHaveLength(5);
    const without = $$('work-diff-without').map((p) => p.textContent);
    expect(without).toEqual([expect.stringMatching(/binary file/), expect.stringMatching(/too large/)]);
    expect($('work-changes-head')?.textContent).toBe(HEAD.slice(0, 7));
    // Where the work lands is text on the page, not only a tooltip.
    expect($('work-changes-base')?.textContent).toBe('Base: main');
  });

  it('takes a line comment and a range comment, and sends the task back with them in one round', async () => {
    const { api, state } = fakeApi(fakeDetail(task()));
    await render(api);

    // One line, on the old side.
    await mounted!.click(lineButton('old', 2));
    await mounted!.type($('work-comment-draft'), 'Why remove it?');
    await mounted!.click($('work-comment-add'));
    // A range, on the new side: 2, then Shift and 4.
    await mounted!.click(lineButton('new', 2));
    await shiftClick(lineButton('new', 4));
    expect(document.querySelectorAll('.work-diff-selected')).toHaveLength(3);
    await mounted!.type($('work-comment-draft'), 'Name these better.');
    await mounted!.click($('work-comment-add'));

    expect($$('work-diff-draft')).toHaveLength(2);
    expect($$('work-review-draft').map((li) => li.textContent)).toEqual([
      expect.stringContaining('src/a.py:2-4'),
      expect.stringContaining('src/a.py:2 (old)'),
    ]);
    // The drafts are kept in the browser until they are sent.
    expect(window.localStorage.getItem(draftsKey('ws', 7))).toContain('Name these better.');

    await mounted!.type($('work-review-body'), 'Two things.');
    state.rounds = [round(1, { by_you: true })];
    await mounted!.click($('work-send-back'));
    for (let i = 0; i < 3; i += 1) await mounted!.flush();

    expect(api.sendBack).toHaveBeenCalledTimes(1);
    const [id, input] = api.sendBack.mock.calls[0] as unknown as [number, { body: string; comments: unknown[]; idempotency_key: string }];
    expect(id).toBe(7);
    expect(input.body).toBe('Two things.');
    expect(input.idempotency_key).toEqual(expect.any(String));
    expect(input.comments).toEqual([
      { path: 'src/a.py', side: 'new', line: 2, end_line: 4, commit: HEAD, text: 'TWO\ntwo and a half\nthree', body: 'Name these better.' },
      { path: 'src/a.py', side: 'old', line: 2, end_line: 2, commit: HEAD, text: 'two', body: 'Why remove it?' },
    ]);
    // Sent: the drafts go, and the round shows in the list.
    expect($$('work-review-draft')).toHaveLength(0);
    expect(window.localStorage.getItem(draftsKey('ws', 7))).toBeNull();
    expect($$('work-round').map((li) => li.textContent)).toEqual([expect.stringContaining('Round 1')]);
  });

  it('keeps the drafts and their key when the send fails, and sends the same key again', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    api.sendBack.mockImplementationOnce(async () => {
      throw new WorkApiError('unknown', 504, 'The result is not known.');
    });
    await render(api);
    await mounted!.type($('work-review-body'), 'Fix the tests.');
    await mounted!.click($('work-send-back'));
    await mounted!.flush();
    expect(($('work-review-body') as HTMLTextAreaElement).value).toBe('Fix the tests.');
    await mounted!.click($('work-send-back'));
    await mounted!.flush();
    const keys = api.sendBack.mock.calls.map((call) => (call as unknown as [number, { idempotency_key: string }])[1].idempotency_key);
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBe(keys[1]);
  });

  it('shows the comments of earlier rounds on their lines, and in the list', async () => {
    const note = fakeNote(5, {
      body: 'See the lines.',
      comments: [
        { path: 'src/a.py', side: 'new', line: 3, end_line: 3, commit: HEAD, text: 'two and a half', body: 'Still here' },
        { path: 'src/a.py', side: 'new', line: 3, end_line: 3, commit: 'd'.repeat(40), text: 'x', body: 'An older head' },
      ],
    });
    const { api } = fakeApi(fakeDetail(task()), { rounds: [round(1, { note })] });
    await render(api);
    // On the diff: only the one made on this head.
    expect($$('work-diff-earlier').map((e) => e.textContent)).toEqual([expect.stringContaining('Still here')]);
    // In the list: both.
    expect($$('work-line-comment').map((e) => e.textContent)).toEqual([
      expect.stringContaining('Still here'),
      expect.stringContaining('An older head'),
    ]);
  });

  it('shows the changes since a round, and all of them when the branch no longer holds its head', async () => {
    const { api } = fakeApi(fakeDetail(task()), { rounds: [round(1), round(2)] });
    await render(api);
    const choice = $('work-changes-since') as HTMLSelectElement;
    expect(Array.from(choice.options).map((o) => o.textContent)).toEqual(['All changes', 'Since round 2', 'Since round 1']);

    await mounted!.select(choice, '2');
    await mounted!.flush();
    expect(api.changes).toHaveBeenLastCalledWith(7, 2, expect.anything());
    // Since a round, the old side is that round's head: no comment goes there.
    expect(document.querySelector('[data-testid="work-diff-line-old"]')).toBeNull();

    api.changes.mockImplementationOnce(async () => {
      throw new WorkApiError('invalid', 422, 'The branch no longer holds that head.');
    });
    await mounted!.select($('work-changes-since'), '1');
    for (let i = 0; i < 3; i += 1) await mounted!.flush();
    expect($('work-round-gone')?.textContent).toContain('Round 1');
    expect($('work-round-gone')?.textContent).toContain('The branch no longer holds that head.');
    expect(api.changes).toHaveBeenLastCalledWith(7, null, expect.anything());
    expect(($('work-changes-since') as HTMLSelectElement).value).toBe('');
  });

  it('shows the pull request card: number and link, state, checks, mergeable, head', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    await render(api);
    expect($('work-pr-link')?.getAttribute('href')).toBe('https://forge.example.test/acme/app/pulls/12');
    expect($('work-pr-link')?.getAttribute('rel')).toBe('noopener noreferrer');
    expect($('work-pr-state')?.textContent).toBe('Open');
    expect($('work-pr-mergeable')?.textContent).toBe('Can merge');
    expect($('work-pr-checks')?.textContent).toBe('1 failing, 1 passing');
    expect($$('work-pr-check').map((li) => [li.querySelector('[role="img"]')?.getAttribute('aria-label'), li.textContent])).toEqual([
      ['failing', 'lint'],
      ['passing', 'test'],
    ]);
    expect($('work-pr-head')?.textContent).toBe(HEAD.slice(0, 7));
    // QA: no landing button.
    expect($('work-land')).toBeNull();
  });

  it('lands the task from Done, and shows the landing and its error', async () => {
    const { api, state } = fakeApi(fakeDetail(task({ stage: 'done' })));
    await render(api);
    expect($('work-send-back')).toBeNull();
    state.landing = landing({
      landing: {
        task_id: 7,
        status: 'failed',
        branch: 'task-7',
        started_at: '2026-12-01T10:00:00Z',
        base: 'main',
        commit: null,
        error: 'The checks failed.',
        ended_at: null,
        git_refused: false,
        pull_request: null,
        pull_number: 12,
        waiting: null,
        branch_note: null,
        version: 2,
      },
    });
    await mounted!.click($('work-land'));
    for (let i = 0; i < 3; i += 1) await mounted!.flush();
    expect(api.land).toHaveBeenCalledWith(7);
    expect($('work-landing-status')?.textContent).toBe('Did not land');
    expect($('work-landing-error')?.textContent).toBe('The checks failed.');
    await mounted!.click($('work-land-retry'));
    expect(api.land).toHaveBeenCalledTimes(2);
  });

  it('reopens a closed pull request, then lands', async () => {
    const closed = landing();
    closed.pull_request = { ...closed.pull_request!, state: 'closed' };
    const { api } = fakeApi(fakeDetail(task({ stage: 'done' })), { landing: closed });
    await render(api);
    expect($('work-land')).toBeNull();
    await mounted!.click($('work-land-reopen'));
    expect(api.land).toHaveBeenCalledWith(7, true);
  });

  it('hides every write from a viewer', async () => {
    const { api } = fakeApi(fakeDetail(task({ stage: 'done', allowed: VIEWER })), { rounds: [round(1)] });
    await render(api);
    expect($('work-pr-card')).not.toBeNull();
    expect($('work-land')).toBeNull();
    expect($('work-land-discard')).toBeNull();
    expect($('work-review')).toBeNull();
    expect(document.querySelector('[data-testid^="work-diff-line-"]')).toBeNull();
  });

  it('says when there is nothing to show, and why', async () => {
    const { api } = fakeApi(fakeDetail(task()), {
      diff: diff({ files: [], head: null, nothing: 'no_repository', reason: 'The project names no repository.' }),
      landing: { task_id: 7, landing: null, pull_request: null, opening: false, starting: false },
    });
    await render(api);
    expect($('work-changes-nothing')?.textContent).toContain('names no repository');
    expect($('work-pr-card')).toBeNull();
  });

  it('says when the branch moved since the diff was read, and reads it again on demand', async () => {
    const { api, state } = fakeApi(fakeDetail(task()));
    await render(api);
    expect($('work-changes-moved')).toBeNull();
    // The forge is read again: the pull request's head is now E.
    const moved = landing();
    moved.pull_request = { ...moved.pull_request!, head_commit: 'e'.repeat(40) };
    state.landing = moved;
    await pullRequestChanged();
    expect($('work-changes-moved')?.textContent).toContain('eeeeeee');
    expect($('work-pr-head')?.textContent).toBe('eeeeeee');
    expect(api.changes).toHaveBeenCalledTimes(1);
    state.diff = diff({ head: 'e'.repeat(40) });
    await mounted!.click($('work-changes-reload'));
    for (let i = 0; i < 3; i += 1) await mounted!.flush();
    expect(api.changes).toHaveBeenCalledTimes(2);
    expect($('work-changes-moved')).toBeNull();
  });

  it('does not say the branch moved when the pull request record is older than the diff', async () => {
    // The builder pushed E: the diff reads the branch live; the pull request has HEAD until the forge is read again.
    const { api, state } = fakeApi(fakeDetail(task()), { diff: diff({ head: 'e'.repeat(40) }) });
    await render(api);
    expect($('work-changes-head')?.textContent).toBe('eeeeeee');
    expect($('work-pr-head')?.textContent).toBe(HEAD.slice(0, 7));
    expect($('work-changes-moved')).toBeNull();
    // A read of the record that still has HEAD says nothing new.
    await pullRequestChanged();
    expect($('work-changes-moved')).toBeNull();
    // A read again of the diff does not make a notice either.
    await mounted!.click($('work-changes-reload'));
    for (let i = 0; i < 3; i += 1) await mounted!.flush();
    expect($('work-changes-moved')).toBeNull();
    // The forge read again: E. Still the diff's head: nothing to say.
    const read = landing();
    read.pull_request = { ...read.pull_request!, head_commit: 'e'.repeat(40) };
    state.landing = read;
    await pullRequestChanged();
    expect($('work-changes-moved')).toBeNull();
  });

  it('keeps what was written while the send was on its way', async () => {
    const { api, state } = fakeApi(fakeDetail(task()));
    const answer = later<{ note: ReturnType<typeof fakeNote>; task: Task; repeated: boolean }>();
    api.sendBack.mockImplementationOnce(() => answer.promise);
    await render(api);
    await mounted!.click(lineButton('new', 2));
    await mounted!.type($('work-comment-draft'), 'Sent with the round.');
    await mounted!.click($('work-comment-add'));
    await mounted!.type($('work-review-body'), 'Round one.');
    await mounted!.click($('work-send-back'));
    // On its way: one more comment, and more text in the note.
    await mounted!.click(lineButton('new', 3));
    await mounted!.type($('work-comment-draft'), 'Written during the send.');
    await mounted!.click($('work-comment-add'));
    await mounted!.type($('work-review-body'), 'Round one. And one more thing.');
    state.rounds = [round(1, { by_you: true })];
    answer.resolve({ note: fakeNote(9), task: { ...state.detail.task, stage: 'review', allowed: null }, repeated: false });
    for (let i = 0; i < 3; i += 1) await mounted!.flush();

    const [, input] = api.sendBack.mock.calls[0] as unknown as [number, { body: string; comments: { body: string }[] }];
    expect(input.body).toBe('Round one.');
    expect(input.comments.map((c) => c.body)).toEqual(['Sent with the round.']);
    expect($$('work-review-draft').map((li) => li.textContent)).toEqual([expect.stringContaining('Written during the send.')]);
    expect(($('work-review-body') as HTMLTextAreaElement).value).toBe('Round one. And one more thing.');
    const kept = window.localStorage.getItem(draftsKey('ws', 7)) ?? '';
    expect(kept).toContain('Written during the send.');
    expect(kept).toContain('And one more thing.');
    expect(kept).not.toContain('Sent with the round.');
  });

  it('says when the round was sent already, and does not say the task moved', async () => {
    const { api, state } = fakeApi(fakeDetail(task()));
    api.sendBack.mockImplementationOnce(async () => ({
      note: fakeNote(9),
      task: { ...state.detail.task, stage: 'qa', allowed: null },
      repeated: true,
    }));
    await render(api);
    await mounted!.type($('work-review-body'), 'Again.');
    await mounted!.click($('work-send-back'));
    for (let i = 0; i < 3; i += 1) await mounted!.flush();
    const titles = currentToasts().map((t) => t.title);
    expect(titles).toContain('This round was sent already');
    expect(titles.some((t) => t.startsWith('Sent back to'))).toBe(false);
  });

  it('shows Land in the column that lands before anything started: no landing, no pull request', async () => {
    const { api } = fakeApi(fakeDetail(task({ stage: 'done' })), {
      landing: { task_id: 7, landing: null, pull_request: null, opening: false, starting: false, lands: true },
    });
    await render(api);
    expect($('work-pr-card')).not.toBeNull();
    expect($('work-landing-none')?.textContent).toContain('has not landed yet');
    await mounted!.click($('work-land'));
    expect(api.land).toHaveBeenCalledWith(7);
  });

  it('shows Discard, not Land, when the answer says its landing is off, with no history line', async () => {
    const { api } = fakeApi(fakeDetail(task({ stage: 'done' })), {
      landing: { task_id: 7, landing: null, pull_request: null, opening: false, starting: false, lands: false },
    });
    await render(api);
    expect($('work-land')).toBeNull();
    expect($('work-land-discard')).not.toBeNull();
  });

  it('keeps a half-written note and a half-written line comment through a change of tab', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    await render(api);
    // A line comment, not added yet.
    await mounted!.click(lineButton('new', 2));
    await mounted!.type($('work-comment-draft'), 'Half a thought');
    await mounted!.click(tab('Task'));
    expect(($('work-tab-changes') as HTMLElement).hidden).toBe(true);
    await mounted!.type($('work-note-draft'), 'A note in progress');
    await mounted!.click(tab('Changes'));
    expect(($('work-comment-draft') as HTMLTextAreaElement).value).toBe('Half a thought');
    await mounted!.click(tab('Task'));
    expect(($('work-note-draft') as HTMLTextAreaElement).value).toBe('A note in progress');
    // The diff was read once: going back to a tab does not read it again.
    expect(api.changes).toHaveBeenCalledTimes(1);
  });

  it('opens the Task tab for the e key, in edit mode', async () => {
    const { api } = fakeApi(fakeDetail(task({ allowed: [...REVIEWER, 'UpdateTask'] })));
    await render(api);
    await act(async () => {
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'e', bubbles: true }));
    });
    await mounted!.flush();
    expect(tab('Task').getAttribute('aria-selected')).toBe('true');
    expect(($('work-tab-task') as HTMLElement).hidden).toBe(false);
  });

  it('keeps two checks of the same name and state apart', async () => {
    const two = landing();
    two.pull_request = {
      ...two.pull_request!,
      checks: [
        { name: 'build', state: 'passing', link: 'https://ci.example.test/a' },
        { name: 'build', state: 'passing', link: 'https://ci.example.test/b' },
      ],
    };
    const errors = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const { api } = fakeApi(fakeDetail(task()), { landing: two });
    await render(api);
    expect($$('work-pr-check')).toHaveLength(2);
    expect(errors.mock.calls.some((call) => String(call[0]).includes('same key'))).toBe(false);
    errors.mockRestore();
  });

  it("says the API's own reason for another refusal of a round", async () => {
    const { api } = fakeApi(fakeDetail(task()), { rounds: [round(1), round(2)] });
    await render(api);
    api.changes.mockImplementationOnce(async () => {
      throw new WorkApiError('invalid', 422, "Round 2 of task #7 has no head: the branch wasn't read when it was sent back.");
    });
    await mounted!.select($('work-changes-since'), '2');
    for (let i = 0; i < 3; i += 1) await mounted!.flush();
    const text = $('work-round-gone')?.textContent ?? '';
    expect(text).toContain('has no head');
    expect(text).not.toContain('rebased');
  });

  it('shows a 403 on the diff as a refusal, not a broken tab', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    api.changes.mockImplementation(async () => {
      throw new WorkApiError('forbidden', 403, 'No GetDiff on acme/app.');
    });
    await render(api);
    expect(document.body.textContent).toContain('You may not read the changes of this repository.');
  });
});
