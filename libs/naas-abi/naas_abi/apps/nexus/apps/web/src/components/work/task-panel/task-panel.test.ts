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
import { WorkShortcutsProvider, useShortcuts } from '@/components/work/work-shortcuts';
import { WorkspaceWorkProvider } from '@/components/work/workspace-work';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { Project, Task, TaskDetail } from '@/lib/work/types';
import { fakeDetail, fakeRun, fakeTask, fakeWorkflow } from '@/lib/work/testing';
import { MAX_FILE_BYTES } from '@/lib/work/task-panel';
import { TaskPanel, type TaskPanelProps } from './task-panel';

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

/** Sessions: the person owns `session-mine`; the others' are refused, as the API refuses them. */
function fakeSessions(): AgentSessionsApi {
  return {
    get: vi.fn(async (id: string) => {
      if (id === 'session-mine') return { id, owner: 'u1' };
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
        state.detail = fakeDetail(theirs);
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

describe('TaskPanel: runs', () => {
  const runs = [
    fakeRun('old', { column: 'scoping', started_at: '2026-12-01T10:00:00Z', session_id: 'session-other' }),
    fakeRun('review', { column: 'review', agent: 'review', started_at: '2026-12-02T10:00:00Z', session_id: 'session-x' }),
    fakeRun('mine', { column: 'scoping', started_at: '2026-12-03T10:00:00Z', status: 'running', session_id: 'session-mine' }),
  ];

  it('groups them by column, newest first, and links the session for its owner only', async () => {
    const { api } = fakeApi(fakeDetail(task(), { runs }));
    await render(api);
    await mounted!.flush();
    const groups = $$('work-run-group').map((group) => [
      group.querySelector('h3')?.textContent,
      Array.from(group.querySelectorAll('[data-testid="work-run"]')).map((run) => run.getAttribute('data-run-id')),
    ]);
    expect(groups).toEqual([
      ['Scoping', ['mine', 'old']],
      ['Review', ['review']],
    ]);
    const links = $$('work-run-open-session');
    expect(links).toHaveLength(1);
    expect(links[0].closest('[data-testid="work-run"]')?.getAttribute('data-run-id')).toBe('mine');
    expect(links[0].getAttribute('href')).toBe('/workspace/ws/agent-sessions/session-mine');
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
    await mounted!.click($('work-archive'));
    await mounted!.flush();
    expect(document.querySelector('[role="alert"]')?.textContent).toContain('The task was not archived: you may not do this.');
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

  it('registers no e and no m for a Viewer', async () => {
    const { api } = fakeApi(fakeDetail(task({ allowed: VIEWER })));
    await render(api);
    await press('e');
    await press('m');
    expect($('work-description-draft')).toBeNull();
    expect($('work-move-dropdown')).toBeNull();
  });
});
