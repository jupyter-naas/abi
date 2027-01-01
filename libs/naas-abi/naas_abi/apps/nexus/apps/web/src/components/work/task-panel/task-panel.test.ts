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

import { currentToasts } from '@/components/ui/toast';
import { useAuthStore, type User } from '@/stores/auth';
import { WorkShortcutsProvider, useShortcuts } from '@/components/work/work-shortcuts';
import { WorkspaceWorkProvider } from '@/components/work/workspace-work';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import { followChanges } from '@/lib/work/changes';
import type { KeptSandbox, Project, Task, TaskDetail, TaskLandingState } from '@/lib/work/types';
import { FAKE_DEFINITION, fakeDetail, fakeEvent, fakeKept, fakeLanding, fakeRun, fakeTask, fakeWorkflow } from '@/lib/work/work.testkit';
import { MAX_FILE_BYTES } from '@/lib/work/task-panel';
import { CHANGES_READ_DELAY_MS } from './use-changes';
import { TaskPanel, type TaskPanelProps } from './task-panel';
import { spentWords } from './task-runs';

const PROJECT: Project = {
  id: 1,
  workspace_id: 'ws',
  name: 'Site',
  instructions: '',
  setup: '',
  use_workspace: false,
  use_organisation: false,
  workflow_id: null,
  pull_requests: false,
  issues: false,
  default_branch: null,
  version: 1,
  allowed: [],
};

const MEMBER = ['GetTask', 'UpdateTask', 'MoveTask', 'ArchiveTask', 'AddNote', 'AddFile', 'LinkTasks', 'StartRun', 'StopRun'];
const VIEWER = ['GetTask'];

const person = (id: string): User => ({ id, email: `${id}@example.invalid`, name: id, createdAt: new Date() });

let mounted: Mounted | null = null;

beforeEach(() => {
  useAuthStore.setState({ user: person('u1'), csrfToken: 'csrf', isAuthenticated: true });
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

/** What `GET /landing` gives; with `nothing`, the task finished with nothing to land. */
function landingState(id: number, nothing: string | null = null): TaskLandingState {
  const landing = nothing === null ? null : fakeLanding(id, { status: 'landed', nothing });
  return { task_id: id, landing, pull_request: null, opening: false, starting: false, lands: true };
}

/** A fake work API: `detail` is what the task read gives (change it to change the next read). */
function fakeApi(start: TaskDetail) {
  const state = { detail: start };
  const api = {
    projects: vi.fn(async () => ({ items: [PROJECT], allowed: [] })),
    workflows: vi.fn(async () => ({ items: [fakeWorkflow()], allowed: [] })),
    board: vi.fn(async () => ({ tasks: [state.detail.task], allowed: {} })),
    task: vi.fn(async () => state.detail),
    updateTask: vi.fn(),
    moveTask: vi.fn(async (_id: number, stage: string) => ({ ...state.detail.task, stage, allowed: null })),
    approveStage: vi.fn(async () => ({ ...state.detail.task, stage: 'done', allowed: null })),
    archiveTask: vi.fn(),
    landing: vi.fn(async (id: number) => landingState(id)),
    checkSandboxes: vi.fn(async (): Promise<{ items: KeptSandbox[] }> => ({ items: [] })),
    takeOver: vi.fn(),
    rounds: vi.fn(async () => ({ items: [] })),
    changes: vi.fn(async () => ({ task_id: 7, files: [], nothing: 'no_repository', reason: 'Nothing to land.' })),
    unarchiveTask: vi.fn(),
    deleteTask: vi.fn(),
    addNote: vi.fn(),
    addFile: vi.fn(async () => ({})),
    removeFile: vi.fn(),
    filePath: (taskId: number, fileId: number) => `/api/work/tasks/${taskId}/files/${fileId}`,
    linkTasks: vi.fn(),
    unlinkTasks: vi.fn(),
    startRun: vi.fn(),
    stopRun: vi.fn(),
    runEventsPath: (taskId: number, runId: string) => `/api/work/tasks/${taskId}/runs/${runId}/events`,
  };
  return { api, state };
}

const SETTINGS = {
  program: 'Claude Code',
  model: { asked: 'claude-sonnet-5', value: 'claude-sonnet-5', source: 'used', refused: false },
  effort: { asked: 'high', value: 'high', source: 'used', refused: false },
};

/**
 * Sessions: the person (`u1` in Nexus, `principal-u1` in IAM) owns `session-mine`; `session-x`
 * is read (as a platform admin may) but is another's; the others' are refused, as the API does.
 */
function fakeSessions(): AgentSessionsApi {
  return {
    get: vi.fn(async (id: string) => {
      if (id === 'session-mine') return { id, owner: 'principal-u1', settings: SETTINGS };
      if (id === 'session-x') return { id, owner: 'principal-u2' };
      throw new Error('not found');
    }),
  } as unknown as AgentSessionsApi;
}

async function render(api: Partial<WorkApi>, props: Partial<TaskPanelProps> = {}, extra?: () => null) {
  const onClose = vi.fn();
  const onOpen = vi.fn();
  function Tree() {
    return createElement(
      WorkShortcutsProvider,
      null,
      createElement(
        WorkspaceWorkProvider,
        { workspaceId: 'ws', enabled: true, api: api as WorkApi },
        extra ? createElement(extra) : null,
        createElement(TaskPanel, {
          taskId: 7,
          size: 'side',
          onClose,
          onOpen,
          sessionsApi: fakeSessions(),
          ...props,
        }),
      ),
    );
  }
  mounted = await mount(Tree, {});
  await mounted.flush();
  await mounted.flush();
  return { onClose, onOpen };
}

const $ = (testId: string) => document.querySelector(`[data-testid="${testId}"]`);
const $$ = (testId: string) => Array.from(document.querySelectorAll(`[data-testid="${testId}"]`));

async function press(key: string, target: EventTarget = document.body) {
  await act(async () => {
    target.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
  });
  await mounted?.flush();
}

/** Open the ⋯ menu of the task, and choose the row that says `label`. */
async function choose(label: string) {
  const trigger = $('work-task-menu') as HTMLElement;
  await act(async () => {
    trigger.focus();
    trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  });
  await mounted!.flush();
  const item = Array.from(document.querySelectorAll('[role="menuitem"]')).find((el) => el.textContent?.includes(label));
  await mounted!.click(item ?? null);
  await mounted!.flush();
}

function task(extra: Partial<Task> = {}): Task {
  return fakeTask(7, { title: 'Ship it', description: 'The old text', stage: 'scoping', edits: { description: 2 }, allowed: MEMBER, ...extra });
}

describe('TaskPanel: the stale-edit flow', () => {
  it('on a 409 shows the stored text; keep mine saves again over the new version', async () => {
    const { api, state } = fakeApi(fakeDetail(task()));
    const theirs = task({ description: 'Their text', edits: { description: 3 }, version: 2 });
    const mine = task({ description: 'My text', edits: { description: 4 }, version: 3, allowed: null });
    api.updateTask
      .mockImplementationOnce(async () => {
        // The 409 read names who saved it; the panel's own read (no history) is older.
        state.detail = fakeDetail(theirs, {
          history: [fakeEvent('e1', { kind: 'edited', field: 'description', by_name: 'Grace', at: new Date().toISOString() })],
        });
        throw new WorkApiError('conflict', 409, 'Someone changed it', { version: 2, edits: { description: 3 } });
      })
      .mockImplementationOnce(async () => {
        state.detail = fakeDetail({ ...mine, allowed: MEMBER });
        return mine;
      });
    await render(api);

    await mounted!.click($('work-description-edit'));
    await mounted!.type($('work-description-draft'), 'My text');
    await mounted!.click($('work-description-save'));
    await mounted!.flush();

    expect(api.updateTask).toHaveBeenNthCalledWith(1, 7, { description: 'My text', versions: { description: 2 } });
    expect($('work-stale-theirs')?.textContent).toContain('Their text');
    expect(document.querySelector('.work-panel-stale')?.textContent).toContain('Grace changed the description');
    // The draft stays.
    expect(($('work-description-draft') as HTMLTextAreaElement).value).toBe('My text');

    await mounted!.click($('work-stale-keep'));
    await mounted!.flush();
    expect(api.updateTask).toHaveBeenNthCalledWith(2, 7, { description: 'My text', versions: { description: 3 } });
    expect($('work-description-draft')).toBeNull();
    expect($('work-stale-theirs')).toBeNull();
    expect(document.body.textContent).toContain('My text');
  });

  it('take theirs drops the draft and shows the stored text', async () => {
    const { api, state } = fakeApi(fakeDetail(task()));
    api.updateTask.mockImplementationOnce(async () => {
      state.detail = fakeDetail(task({ description: 'Their text', edits: { description: 3 }, version: 2 }));
      throw new WorkApiError('conflict', 409, 'Someone changed it', { version: 2, edits: { description: 3 } });
    });
    await render(api);

    await mounted!.click($('work-description-edit'));
    await mounted!.type($('work-description-draft'), 'My text');
    await mounted!.click($('work-description-save'));
    await mounted!.flush();
    await mounted!.click($('work-stale-take'));
    await mounted!.flush();

    expect(api.updateTask).toHaveBeenCalledTimes(1);
    expect($('work-description-draft')).toBeNull();
    expect(document.body.textContent).toContain('Their text');
    expect(document.body.textContent).not.toContain('My text');
  });
});

describe('TaskPanel: the title', () => {
  it('Esc leaves an unchanged title, and keeps a changed one', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    await render(api);
    await mounted!.click($('work-title-edit'));
    await press('Escape', $('work-title-input')!);
    expect($('work-title-input')).toBeNull();

    await mounted!.click($('work-title-edit'));
    await mounted!.type($('work-title-input'), 'Ship it now');
    await press('Escape', $('work-title-input')!);
    expect(($('work-title-input') as HTMLInputElement | null)?.value).toBe('Ship it now');
  });
});

describe('TaskPanel: files', () => {
  function pick(files: File[]) {
    const input = $('work-file-input') as HTMLInputElement;
    Object.defineProperty(input, 'files', { value: files, configurable: true });
    return act(async () => {
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
  }

  function fileOf(name: string, size: number): File {
    const file = new File(['x'], name, { type: 'application/octet-stream' });
    Object.defineProperty(file, 'size', { value: size });
    return file;
  }

  it('refuses a file over 25 MB before the upload', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    await render(api);
    await pick([fileOf('video.mp4', MAX_FILE_BYTES + 1)]);
    await mounted!.flush();
    expect(api.addFile).not.toHaveBeenCalled();
    expect(document.body.textContent).toContain('video.mp4 is 25 MB: a file can be at most 25 MB.');
  });

  it('sends a file within the limit', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    await render(api);
    const file = fileOf('notes.txt', 1200);
    await pick([file]);
    await mounted!.flush();
    expect(api.addFile).toHaveBeenCalledWith(7, 'notes.txt', file, 'application/octet-stream');
  });
});

describe('TaskPanel: Approve', () => {
  it("shows in a column with a person's gate when the caller holds ApproveStage", async () => {
    const { api } = fakeApi(fakeDetail(task({ stage: 'qa', allowed: [...MEMBER, 'ApproveStage'] })));
    await render(api);
    expect($('work-approve')).not.toBeNull();
    await mounted!.click($('work-approve'));
    await mounted!.flush();
    expect(api.approveStage).toHaveBeenCalledWith(7, 'done');
  });

  it('does not show without ApproveStage', async () => {
    const { api } = fakeApi(fakeDetail(task({ stage: 'qa' })));
    await render(api);
    expect($('work-approve')).toBeNull();
  });

  it('does not show in a column with no gate, with ApproveStage', async () => {
    const { api } = fakeApi(fakeDetail(task({ stage: 'review', allowed: [...MEMBER, 'ApproveStage'] })));
    await render(api);
    expect($('work-approve')).toBeNull();
  });
});

describe('TaskPanel: a landing that failed', () => {
  const failing = async (stage: string) => {
    const { api } = fakeApi(fakeDetail(task({ stage, allowed: [...MEMBER, 'LandTask'] })));
    const definition = { ...FAKE_DEFINITION, columns: FAKE_DEFINITION.columns.map((column) => ({ ...column, lands: column.final })) };
    api.workflows.mockResolvedValue({ items: [fakeWorkflow({ definition })], allowed: [] });
    api.landing.mockImplementation(async (id: number) => ({ ...landingState(id), landing: fakeLanding(id, { status: 'failed', error: 'The checks failed.' }) }));
    await render(api);
  };
  const sign = () => document.querySelector('[aria-current="step"] [data-state-sign]')?.getAttribute('data-state-sign');

  it('is red in the column that lands, and no more once the task went back', async () => {
    await failing('done');
    expect($('work-landing-failed')).not.toBeNull();
    const red = sign();
    await mounted!.unmount();
    await failing('qa');
    expect($('work-landing-failed')).toBeNull();
    expect([red, sign()]).toEqual(['fail', 'need']);
  });
});

describe('TaskPanel: the subtasks of an archived task', () => {
  it('are read from the archive, and counted', async () => {
    const at = '2026-12-02T00:00:00Z';
    const { api } = fakeApi(fakeDetail(task({ stage: 'done', subtask_ids: [8], archived_at: at })));
    api.board.mockImplementation((async (_ws: string, read: { archived?: boolean }) => ({
      tasks: read.archived ? [fakeTask(8, { title: 'A part', stage: 'done', parent_id: 7, archived_at: at })] : [],
      allowed: {},
    })) as never);
    await render(api);
    expect($('work-subtasks')?.textContent).toContain('1 of 1');
    expect($('work-subtask')?.textContent).toContain('A part');
    // Only its own subtasks, not the whole archive.
    expect(api.board).toHaveBeenCalledWith('ws', { archived: true, taskIds: [8] }, expect.anything());
  });

  it('still show when one of the reads fails: each has at most 100 tasks', async () => {
    const at = '2026-12-02T00:00:00Z';
    const ids = Array.from({ length: 130 }, (_, index) => 100 + index);
    const { api } = fakeApi(fakeDetail(task({ stage: 'done', subtask_ids: ids, archived_at: at })));
    api.board.mockImplementation((async (_ws: string, read: { archived?: boolean; taskIds?: number[] }) => {
      if (!read.archived) return { tasks: [], allowed: {} };
      if (read.taskIds!.length === 100) throw new Error('no answer');
      return { tasks: read.taskIds!.map((id) => fakeTask(id, { title: `Part ${id}`, stage: 'done', parent_id: 7, archived_at: at })), allowed: {} };
    }) as never);
    await render(api);
    expect($('work-subtasks')?.textContent).toContain('Part 229');
  });
});

describe('TaskPanel: the Changes tab', () => {
  const changes = async (stage: string, allowed: string[]) => {
    const { api } = fakeApi(fakeDetail(task({ stage, allowed })));
    await render(api, { initialTab: 'changes' });
    return { box: $('work-review') !== null, step: $('work-next-step') !== null, note: document.querySelector('.work-panel-footer')?.hasAttribute('hidden') === false };
  };

  it('has the review box, or else the next step and the note field: never neither', async () => {
    // What waits is an approval of what was built: the box has it.
    expect(await changes('qa', [...MEMBER, 'ApproveStage'])).toEqual({ box: true, step: false, note: false });
    await mounted!.unmount();
    // A person's edge that starts the work: nothing is built, so nothing to review.
    expect(await changes('incoming', [...MEMBER, 'ApproveStage'])).toMatchObject({ box: false, note: true });
  });
});

describe('spentWords', () => {
  const run = { started_at: '2026-12-01T10:00:00Z', ended_at: '2026-12-01T10:08:00Z' };
  const cost = { context_used: null, context_size: null, cost: 0.42, currency: 'USD' };

  it('is the time and the cost of a run that ended, and only what is known', () => {
    expect(spentWords(run, { usage: cost })).toBe('8 min · $0.42');
    expect(spentWords(run, { usage: null })).toBe('8 min');
    expect(spentWords({ ...run, ended_at: null }, { usage: cost })).toBe('$0.42');
    expect(spentWords({ ...run, ended_at: null }, {})).toBe('');
  });
});

describe('TaskPanel: runs', () => {
  const runs = [
    fakeRun('old', { column: 'scoping', started_at: '2026-12-01T10:00:00Z', session_id: 'session-other' }),
    fakeRun('review', { column: 'review', agent: 'review', started_at: '2026-12-02T10:00:00Z', session_id: 'session-x' }),
    fakeRun('mine', { column: 'scoping', started_at: '2026-12-03T10:00:00Z', status: 'running', session_id: 'session-mine' }),
  ];

  it('lists them newest first, and links the session for its owner only', async () => {
    // The task read names the caller as a session's owner does: not by the Nexus user id.
    const { api } = fakeApi(fakeDetail(task(), { runs, you: 'principal-u1' }));
    await render(api);
    await mounted!.flush();
    expect($$('work-run').map((run) => run.getAttribute('data-run-id'))).toEqual(['mine', 'review', 'old']);
    // What its agent works with, on the runs whose session they may read; the others say it once opened.
    const line = (id: string) =>
      document.querySelector(`[data-run-id="${id}"] [data-testid="agent-settings-line"]`)?.textContent ?? null;
    expect(line('mine')).toBe('Claude Code · Sonnet 5 · High');
    expect(line('old')).toBeNull();

    const open = (id: string) => mounted!.click(document.querySelector(`[data-run-id="${id}"] [data-testid="work-run-events"]`));
    await open('old');
    expect($('work-run-session')).not.toBeNull();
    expect($('work-run-open-session')).toBeNull();
    // Esc goes back to the task, not to the board.
    await press('Escape');
    expect($('work-run-session')).toBeNull();
    await open('mine');
    expect($('work-run-open-session')?.getAttribute('href')).toBe('/workspace/ws/agent-sessions/session-mine');
    await mounted!.click($('work-run-back'));
    expect($('work-run-session')).toBeNull();
  });

  it('says the time and the cost of a run only to a reader of its session', async () => {
    const ended = (id: string, session_id: string) => fakeRun(id, { started_at: '2026-12-01T10:00:00Z', ended_at: '2026-12-01T10:08:00Z', session_id });
    const { api } = fakeApi(fakeDetail(task(), { runs: [ended('mine', 'session-mine'), ended('old', 'session-other')], you: 'principal-u1' }));
    await render(api);
    await mounted!.flush();
    expect(document.querySelector('[data-run-id="mine"] [data-testid="work-run-spent"]')?.textContent).toBe('8 min');
    expect(document.querySelector('[data-run-id="old"] [data-testid="work-run-spent"]')).toBeNull();
  });

  it('shows Stop only on a live run, to a caller who holds StopRun, and says a refusal', async () => {
    const { api } = fakeApi(fakeDetail(task(), { runs }));
    api.stopRun.mockRejectedValue(new WorkApiError('unavailable', 503, 'No agent runs in this process'));
    await render(api);
    expect($$('work-run-stop')).toHaveLength(1);
    await mounted!.click($('work-run-stop'));
    // ConfirmDialog: its confirm button.
    const confirm = Array.from(document.querySelectorAll('button')).find((b) => b.textContent === 'Stop' && b.closest('[role="dialog"]'));
    await mounted!.click(confirm ?? null);
    await mounted!.flush();
    expect(api.stopRun).toHaveBeenCalledWith(7, 'mine');
  });

  it('says how many starts are ahead of a run that waits for a free place, and Stop ends its wait', async () => {
    const waiting = fakeRun('w', { status: 'waiting', session_id: null, ahead: 2 });
    const { api } = fakeApi(fakeDetail(task(), { runs: [waiting] }));
    api.stopRun.mockResolvedValue({ ...waiting, status: 'stopped', ahead: null });
    await render(api);
    expect($('work-run')?.querySelector('[role="img"]')?.getAttribute('aria-label')).toBe('Waiting for a free place');
    expect($('work-run-wait')?.textContent).toBe('2 agents are ahead. It starts by itself.');
    await mounted!.click($('work-run-stop'));
    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog?.textContent).toContain('Stop this wait?');
    await mounted!.click(Array.from(dialog?.querySelectorAll('button') ?? []).find((b) => b.textContent === 'Stop') ?? null);
    await mounted!.flush();
    expect(api.stopRun).toHaveBeenCalledWith(7, 'w');
    expect(currentToasts().map((toast) => toast.title)).toContain('The agent no longer waits');
  });

  it('gives no Stop without StopRun', async () => {
    const { api } = fakeApi(fakeDetail(task({ allowed: VIEWER }), { runs }));
    await render(api);
    expect($('work-run-stop')).toBeNull();
  });
});

describe('TaskPanel: what the caller may do', () => {
  it('shows a Viewer the whole task and no write action', async () => {
    const { api } = fakeApi(
      fakeDetail(task({ allowed: VIEWER, stage: 'review' }), {
        runs: [fakeRun('r', { status: 'running', column: 'review' })],
      }),
    );
    await render(api);
    expect($('work-panel-title')?.textContent).toBe('Ship it');
    expect(document.body.textContent).toContain('The old text');
    for (const id of [
      'work-description-edit',
      'work-title-edit',
      'work-move',
      'work-archive',
      'work-approve',
      'work-task-menu',
      'work-note-add',
      'work-file-input',
      'work-after-add',
      'work-run-start',
      'work-run-stop',
    ]) {
      expect($(id), id).toBeNull();
    }
  });

  it('shows a 403 as a notice in the panel', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    api.archiveTask.mockRejectedValue(new WorkApiError('forbidden', 403, 'Access denied'));
    await render(api);
    await choose('Archive');
    expect(document.querySelector('[role="alert"]')?.textContent).toContain('The task was not archived: you may not do this.');
  });
});

describe('TaskPanel: an archived task', () => {
  it('shows Unarchive, Delete and Stop, and no other write action', async () => {
    const { api } = fakeApi(
      fakeDetail(task({ archived_at: '2026-12-05T10:00:00Z', stage: 'qa', allowed: [...MEMBER, 'ApproveStage', 'DeleteTask'] }), {
        runs: [fakeRun('r', { status: 'running', column: 'qa' })],
      }),
    );
    await render(api);
    expect($('work-unarchive')).not.toBeNull();
    expect($('work-task-menu')).not.toBeNull();
    expect($('work-run-stop')).not.toBeNull();
    for (const id of [
      'work-description-edit',
      'work-title-edit',
      'work-move',
      'work-archive',
      'work-approve',
      'work-note-add',
      'work-file-input',
      'work-after-add',
      'work-run-start',
    ]) {
      expect($(id), id).toBeNull();
    }
    // Nor their keys.
    await press('e');
    expect($('work-description-draft')).toBeNull();
  });
});

describe('TaskPanel: delete', () => {
  it('closes the panel and does not read the deleted task again', async () => {
    const { api } = fakeApi(fakeDetail(task({ allowed: [...MEMBER, 'DeleteTask'] })));
    api.deleteTask.mockResolvedValue(undefined);
    const { onClose } = await render(api);
    await choose('Delete the task');
    const dialog = document.querySelector('[role="dialog"]');
    await mounted!.type(dialog?.querySelector('input') ?? null, '7');
    const reads = api.task.mock.calls.length;
    const confirm = Array.from(dialog?.querySelectorAll('button') ?? []).find((b) => b.textContent === 'Delete');
    await mounted!.click(confirm ?? null);
    await mounted!.flush();
    expect(api.deleteTask).toHaveBeenCalledWith(7);
    expect(onClose).toHaveBeenCalledOnce();
    expect(api.task.mock.calls.length).toBe(reads);
  });
});

describe('TaskPanel: a task with nothing to land', () => {
  const NOTICE = "Nothing to land: the project named no repository when this task finished. The work is only in the task's sandbox and files.";
  const dialog = () => document.querySelector('[role="dialog"]');
  const inDialog = (label: string) => Array.from(dialog()?.querySelectorAll('button') ?? []).find((b) => b.textContent === label) ?? null;

  /** `holds`: the tasks that hold the only copy of their work; `fails`: those whose landing is not read. */
  async function open(holds: number[], subtasks: number[] = [], fails: number[] = []) {
    const { api } = fakeApi(fakeDetail(task({ stage: 'done', subtask_ids: subtasks, allowed: [...MEMBER, 'DeleteTask'] })));
    api.landing.mockImplementation(async (id: number) => {
      if (fails.includes(id)) throw new WorkApiError('unavailable', 503, 'No answer');
      return landingState(id, holds.includes(id) ? 'no_repository' : null);
    });
    api.archiveTask.mockResolvedValue(undefined);
    await render(api);
    return api;
  }

  async function askDelete() {
    await choose('Delete the task');
  }

  it('says so at the top of the page, on each tab', async () => {
    await open([7]);
    expect($('work-kept-sandbox')?.textContent).toBe(NOTICE);
    const changes = Array.from(document.querySelectorAll('[role="tab"]')).find((tab) => tab.textContent?.startsWith('Changes'));
    await mounted!.click(changes ?? null);
    await mounted!.flush();
    expect($('work-tab-task')?.hasAttribute('hidden')).toBe(true);
    expect($('work-kept-sandbox')?.closest('[hidden]')).toBeNull();
  });

  it('says nothing more once the task is worked on again: its landing is gone', async () => {
    const api = await open([7]);
    expect($('work-kept-sandbox')).not.toBeNull();
    api.landing.mockImplementation(async (id: number) => landingState(id));
    const [{ onChange }] = vi.mocked(followChanges).mock.lastCall!;
    await act(async () => {
      onChange({ workspace: 'ws', project: 1, documents: [{ collection: 'task_landings', id: '7', deleted: true }] });
      await new Promise((resolve) => setTimeout(resolve, CHANGES_READ_DELAY_MS + 50));
    });
    await mounted!.flush();
    expect($('work-kept-sandbox')).toBeNull();
    await askDelete();
    expect(dialog()?.textContent).not.toContain('only copy');
  });

  it('says nothing for a task that landed, or whose landing was not read', async () => {
    await open([]);
    expect($('work-kept-sandbox')).toBeNull();
    await mounted!.unmount();
    await open([], [], [7]);
    expect($('work-kept-sandbox')).toBeNull();
  });

  it('asks before Archive, and archives once the person confirms', async () => {
    const api = await open([7]);
    await choose('Archive');
    expect(dialog()?.textContent).toContain('The only copy of its work, in its sandbox and files, goes too.');
    expect(api.archiveTask).not.toHaveBeenCalled();
    await mounted!.click(inDialog('Archive'));
    await mounted!.flush();
    expect(api.archiveTask).toHaveBeenCalledExactlyOnceWith(7);
    expect(dialog()).toBeNull();
  });

  it('archives nothing when the person cancels', async () => {
    const api = await open([7]);
    await choose('Archive');
    await mounted!.click(inDialog('Cancel'));
    await mounted!.flush();
    expect(api.archiveTask).not.toHaveBeenCalled();
  });

  it('archives any other task at once, as before', async () => {
    const api = await open([], [8]);
    await choose('Archive');
    expect(dialog()).toBeNull();
    expect(api.archiveTask).toHaveBeenCalledExactlyOnceWith(7);
  });

  it("counts a parent's subtasks", async () => {
    await open([7, 8, 9], [8, 9, 10]);
    await choose('Archive');
    expect(dialog()?.textContent).toContain('The only copy of the work of 2 subtasks goes too.');
  });

  it('says that it could not check, never that nothing is lost', async () => {
    const api = await open([], [], [7]);
    await choose('Archive');
    expect(dialog()?.textContent).toContain('It could not be checked whether the only copy of its work goes too.');
    expect(api.archiveTask).not.toHaveBeenCalled();
    await mounted!.click(inDialog('Cancel'));
    await askDelete();
    expect(dialog()?.textContent).toContain('It could not be checked');
    expect(dialog()?.textContent).toContain('their sandboxes are deleted');
  });

  it('says it in the dialog of Delete', async () => {
    await open([7, 8], [8]);
    await askDelete();
    expect(dialog()?.textContent).toContain('The only copy of its work, in its sandbox and files, goes too.');
    expect(dialog()?.textContent).toContain('The only copy of the work of 1 subtask goes too.');
    expect(dialog()?.textContent).toContain('their sandboxes are deleted');
  });
});

describe('TaskPanel: a sandbox that stays', () => {
  const notice = () => $('work-kept-sandbox')?.textContent ?? null;
  const ADMIN = [...MEMBER, 'TakeOverWork'];
  const inDialog = (label: string) =>
    Array.from(document.querySelectorAll('[role="dialog"] button')).find((b) => b.textContent === label) ?? null;

  async function open(kept: KeptSandbox[], allowed: string[] = MEMBER) {
    const fake = fakeApi(fakeDetail(task({ stage: 'done', allowed }), { kept }));
    await render(fake.api);
    return fake;
  }

  it('says why, and what takes it away; and nothing when no sandbox stays', async () => {
    const { state } = await open([fakeKept({ why: 'failed' }), fakeKept({ run_id: 'r2', why: 'failed' })]);
    expect(notice()).toBe(
      'The sandbox of this task is kept: its landing failed. It goes when the work lands or is discarded, or when the task is archived or deleted.',
    );
    expect($('work-take-over')).toBeNull();
    state.detail = { ...state.detail, kept: [] }; // landed since
    const [{ onChange }] = vi.mocked(followChanges).mock.lastCall!;
    await act(async () => {
      onChange({ workspace: 'ws', project: 1, documents: [{ collection: 'runs', id: '7:r1', deleted: false }] });
      await new Promise((resolve) => setTimeout(resolve, 400));
    });
    await mounted!.flush();
    expect(notice()).toBeNull();
  });

  it('makes one notice of a task with no repository and its sandbox', async () => {
    const { api } = fakeApi(fakeDetail(task({ stage: 'done' }), { kept: [fakeKept({ why: 'only_copy' })] }));
    api.landing.mockImplementation(async (id: number) => landingState(id, 'no_repository'));
    await render(api);
    expect($$('work-kept-sandbox')).toHaveLength(1);
    expect(notice()).toContain('The work is only in the task\'s sandbox and files. The sandbox goes when the task is archived or deleted.');
    expect(notice()).not.toContain('is kept');
  });

  it('offers the take-over to an administrator only', async () => {
    await open([fakeKept({ left: true })]);
    expect(notice()).toContain('has no role in this workspace now');
    expect(notice()).toContain('A workspace administrator can take the work over.');
    expect($('work-take-over')).toBeNull();
    await mounted!.unmount();
    await open([fakeKept({ left: true })], ADMIN);
    expect($('work-take-over')).not.toBeNull();
    expect(notice()).not.toContain('A workspace administrator can');
    await mounted!.unmount();
    await open([fakeKept()], ADMIN); // its person is still here
    expect($('work-take-over')).toBeNull();
  });

  it('asks in the colour of a request only the person who can answer', async () => {
    const tone = () => $('work-kept-sandbox')?.getAttribute('data-tone');
    await open([fakeKept({ left: true })], ADMIN);
    expect(tone()).toBe('need');
    await mounted!.unmount();
    await open([fakeKept({ left: true })]);
    expect(tone()).toBe('wait');
    await mounted!.unmount();
    await open([fakeKept({ left: true, taking: true })], ADMIN);
    expect(tone()).toBe('wait');
    await mounted!.unmount();
    await open([fakeKept({ why: 'unpushed' })], ADMIN); // no one has to answer: a calm notice
    expect($('work-kept-sandbox')?.innerHTML).not.toContain('amber');
  });

  it('says that Archive looks into the sandboxes, until it knows', async () => {
    const { api } = await open([fakeKept({ why: 'unpushed' })], [...MEMBER, 'ArchiveTask']);
    let answer: (value: { items: KeptSandbox[] }) => void = () => {};
    api.checkSandboxes.mockImplementation(() => new Promise((resolve) => (answer = resolve)));
    await choose('Archive');
    expect($('work-archive-checking')?.textContent).toBe('Checking its sandbox…');
    expect(api.archiveTask).not.toHaveBeenCalled();
    await act(async () => answer({ items: [] }));
    await mounted!.flush();
    expect($('work-archive-checking')).toBeNull();
  });

  it('takes the work over once the person confirms, and says where it is and what stays', async () => {
    const { api } = await open([fakeKept({ left: true })], ADMIN);
    api.takeOver.mockResolvedValue({ task_id: 7, running: false, branch: 'work/7', commit: 'abc', file: null, left: ['stashed changes'] });
    await mounted!.click($('work-take-over'));
    await mounted!.flush();
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain('You do not get the chat or the logins');
    expect(api.takeOver).not.toHaveBeenCalled();
    const reads = api.task.mock.calls.length;
    await mounted!.click(inDialog('Take over the work'));
    await mounted!.flush();
    expect(api.takeOver).toHaveBeenCalledExactlyOnceWith(7);
    const said = currentToasts().at(-1);
    expect(said?.title).toBe('You took over the work');
    expect(said?.detail).toBe('It is on the branch work/7. The next run starts from there. Only the old sandbox still has: stashed changes. That sandbox is kept.');
    expect(api.task.mock.calls.length).toBeGreaterThan(reads);
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  });

  it('says that the forge has all of the work, when a take-over had nothing to save', async () => {
    const { api } = await open([fakeKept({ left: true })], ADMIN);
    api.takeOver.mockResolvedValue({ task_id: 7, running: false, branch: null, commit: null, file: null, left: [] });
    await mounted!.click($('work-take-over'));
    await mounted!.click(inDialog('Take over the work'));
    await mounted!.flush();
    expect(currentToasts().at(-1)?.detail).toBe('The forge has all of its last commit already, so there was nothing to save.');
  });

  it('says why a take-over was refused, now or in the background', async () => {
    const { api } = await open([fakeKept({ left: true })], ADMIN);
    api.takeOver.mockRejectedValue(new WorkApiError('invalid', 422, 'Its work folder is over 25 MB.'));
    await mounted!.click($('work-take-over'));
    await mounted!.click(inDialog('Take over the work'));
    await mounted!.flush();
    expect($('work-take-over-refused')?.textContent).toBe('The work was not taken over: Its work folder is over 25 MB.');
    await mounted!.unmount();
    await open([fakeKept({ left: true, refused: 'The forge refused.' })], ADMIN);
    expect($('work-take-over-refused')?.textContent).toBe('The work was not taken over: The forge refused.');
    await mounted!.unmount();
    await open([fakeKept({ left: true, taking: true, refused: 'The forge refused.' })], ADMIN);
    expect(notice()).toContain('The work is being taken over…');
    expect($('work-take-over')).toBeNull();
    expect($('work-take-over-refused')).toBeNull();
  });
});

describe('TaskPanel: comes after', () => {
  const other = fakeTask(12, { project_id: 3, title: 'Other project task', stage: 'review' });

  it("reads the workspace's tasks when it has none of the board's (a filtered board), and searches them", async () => {
    const { api, state } = fakeApi(fakeDetail(task()));
    api.board.mockImplementation(async () => ({ tasks: [state.detail.task, other], allowed: {} }));
    await render(api, { tasks: null });
    await mounted!.click($('work-after-add'));
    await mounted!.flush();
    await mounted!.type($('work-after-search'), 'other');
    expect(api.board).toHaveBeenCalledWith('ws', {}, expect.anything());
    expect($$('work-after-candidate').map((el) => el.textContent)).toEqual([expect.stringContaining('Other project task')]);
  });

  it('sends one link for two quick Enter presses', async () => {
    const { api, state } = fakeApi(fakeDetail(task()));
    api.board.mockImplementation(async () => ({ tasks: [state.detail.task, other], allowed: {} }));
    let answer: (value: unknown) => void = () => undefined;
    api.linkTasks.mockImplementation(() => new Promise((resolve) => (answer = resolve)));
    await render(api);
    await mounted!.click($('work-after-add'));
    await mounted!.flush();
    const search = $('work-after-search')!;
    await mounted!.type(search, '12');
    await press('Enter', search);
    await press('Enter', search);
    expect(api.linkTasks).toHaveBeenCalledTimes(1);
    expect(api.linkTasks).toHaveBeenCalledWith(7, 12);
    await act(async () => answer({}));
  });
});

describe('TaskPanel: full size', () => {
  it("goes back to the board's List view (the phone's board)", async () => {
    const { api } = fakeApi(fakeDetail(task()));
    await render(api, { size: 'full' });
    expect(document.querySelector('.work-panel-back')?.getAttribute('href')).toBe('/workspace/ws/work?view=list');
  });
});

describe('TaskPanel: keys', () => {
  it('e edits the description, [ and ] open the previous and next task, Esc closes', async () => {
    const { api } = fakeApi(fakeDetail(task()));
    const { onClose, onOpen } = await render(api, { order: [5, 7, 9] });
    await press('e');
    expect($('work-description-draft')).not.toBeNull();
    // No key acts while the focus is in a field.
    await press(']', $('work-description-draft')!);
    expect(onOpen).not.toHaveBeenCalled();

    await press('[');
    expect(onOpen).toHaveBeenLastCalledWith(5);
    await press(']');
    expect(onOpen).toHaveBeenLastCalledWith(9);
    await press('Escape');
    expect(onClose).toHaveBeenCalledOnce();
  });

  it("m opens Move to…, in place of the board's own m", async () => {
    const { api } = fakeApi(fakeDetail(task()));
    const board = vi.fn();
    function Board() {
      useShortcuts([{ keys: ['m'], label: 'Move the card', run: board }]);
      return null;
    }
    await render(api, {}, Board);
    // jsdom sends the window a blur when the menu takes the focus after an earlier test focused
    // a field, and Radix closes a menu on a window blur. A browser sends none.
    const quiet = (event: Event) => event.stopImmediatePropagation();
    window.addEventListener('blur', quiet, { capture: true });
    await press('m');
    window.removeEventListener('blur', quiet, { capture: true });
    expect(board).not.toHaveBeenCalled();
    expect($('work-move-dropdown')).not.toBeNull();
  });

  it('Move to… does not offer a column that the caller may not approve, and says why', async () => {
    const { api } = fakeApi(fakeDetail(task({ stage: 'qa' })));
    await render(api);
    const quiet = (event: Event) => event.stopImmediatePropagation();
    window.addEventListener('blur', quiet, { capture: true });
    await press('m');
    window.removeEventListener('blur', quiet, { capture: true });
    const items = [...document.querySelectorAll<HTMLElement>('[role^="menuitem"]')];
    const item = (label: string) => items.find((i) => i.textContent?.includes(label));
    expect(item('Done')?.hasAttribute('data-disabled')).toBe(true);
    expect(item('Done')?.title).toBe('This move approves a stage: you may not approve it.');
    expect(item('Review')?.hasAttribute('data-disabled')).toBe(false);
  });

  it('registers no e and no m for a Viewer', async () => {
    const { api } = fakeApi(fakeDetail(task({ allowed: VIEWER })));
    await render(api);
    await press('e');
    await press('m');
    expect($('work-description-draft')).toBeNull();
    expect($('work-move-dropdown')).toBeNull();
  });
});
