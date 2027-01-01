// @vitest-environment jsdom
/**
 * The schedules page, mounted with a fake work API: the list and what each person sees, the
 * form with its preview and its errors, the actions with their error states, and the live
 * updates of the workspace's changes.
 */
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
  usePathname: () => '/workspace/ws/work/schedules',
  useSearchParams: () => new URLSearchParams(),
}));

/** The workspace's change stream: each test drives it with `live`. */
const live = vi.hoisted(() => ({
  onChange: null as null | ((change: unknown) => void),
  onSync: null as null | ((reason: string) => void),
}));
vi.mock('@/lib/work/changes', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/work/changes')>();
  return {
    ...real,
    followChanges: vi.fn(
      ({ signal, onChange, onSync }: { signal: AbortSignal; onChange: (c: unknown) => void; onSync: (r: string) => void }) => {
        live.onChange = onChange;
        live.onSync = onSync;
        return new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()));
      },
    ),
  };
});

import { toast } from '@/components/ui/toast';
import { WorkShortcutsProvider } from '@/components/work/work-shortcuts';
import { WorkspaceWorkProvider } from '@/components/work/workspace-work';
import WorkSchedulesRoute from '@/app/workspace/[workspaceId]/work/schedules/schedules';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import { PREVIEW_DELAY_MS } from '@/lib/work/schedules';
import { ADMIN_SCHEDULE, fakeSchedule, fakeTask, fakeWorkflow } from '@/lib/work/work.testkit';
import type { Project, Schedule } from '@/lib/work/types';
import { HandOverDialog, ScheduleFilesDialog, candidatesOf } from './schedule-dialogs';

const ADMIN_PROJECT = ['GetProject', 'UpdateProject', 'DeleteProject', 'CreateTask', 'CreateSchedule'];
const VIEWER_PROJECT = ['GetProject'];

function project(id: number, name: string, allowed: string[]): Project {
  return {
    id,
    workspace_id: 'ws',
    name,
    instructions: '',
    setup: '',
    use_workspace: false,
    use_organisation: false,
    workflow_id: null,
    pull_requests: false,
    issues: false,
    default_branch: null,
    version: 1,
    allowed,
  };
}

/** A time of the day `days` from now, in UTC. */
const inDays = (days: number, hour: number) => {
  const date = new Date(Date.now() + days * 86_400_000);
  date.setUTCHours(hour, 0, 0, 0);
  return date.toISOString();
};
const AT = '2026-12-08T09:00:00Z';
const DUE = ['2026-12-08T09:00:00Z', '2026-12-09T09:00:00Z', '2026-12-10T09:00:00Z', '2026-12-11T09:00:00Z', '2026-12-14T09:00:00Z'];

/** A fake work API: `state.schedules` is what the list read gives (change it to change the next read). */
function fakeApi(schedules: Schedule[], projectAllowed: string[]) {
  const state = { schedules };
  const api = {
    projects: vi.fn(async () => ({ items: [project(1, 'Site', projectAllowed), project(2, 'App', projectAllowed)], allowed: [] })),
    workflows: vi.fn(async () => ({ items: [fakeWorkflow()], allowed: [] })),
    workflowOptions: vi.fn(async () => ({
      limits: { columns: 15, agents_per_column: 4 },
      profiles: [{ id: 'claude-code', name: 'Claude Code', models: ['opus'], efforts: ['low', 'high'] }],
    })),
    board: vi.fn(async (_ws: string, params: { taskIds?: number[] } = {}) => ({
      tasks: (params.taskIds ?? []).map((id) => fakeTask(id, { stage: 'review' })),
      allowed: {},
    })),
    schedules: vi.fn(async () => ({ items: state.schedules })),
    schedule: vi.fn(async (id: number) => {
      const found = state.schedules.find((s) => s.id === id);
      if (!found) throw new WorkApiError('not_found', 404, 'Not found');
      return found;
    }),
    previewSchedule: vi.fn(async () => ({ due: DUE })),
    createSchedule: vi.fn(async (projectId: number, input: { title: string; cron: string; timezone: string }) =>
      fakeSchedule(50, { project_id: projectId, ...input, allowed: ADMIN_SCHEDULE, owner_is_you: true }),
    ),
    updateSchedule: vi.fn(),
    deleteSchedule: vi.fn(async () => undefined),
    pauseSchedule: vi.fn(async (id: number) => ({ ...state.schedules.find((s) => s.id === id)!, paused: true, version: 9 })),
    resumeSchedule: vi.fn(),
    runSchedule: vi.fn(),
    handOverSchedule: vi.fn(),
    addScheduleFile: vi.fn(async () => ({})),
    removeScheduleFile: vi.fn(async () => undefined),
    scheduleFilePath: (scheduleId: number, fileId: number) => `/api/work/schedules/${scheduleId}/files/${fileId}`,
  };
  return { api, state };
}

let mounted: Mounted | null = null;

beforeEach(() => {
  live.onChange = null;
  live.onSync = null;
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

async function render(api: Partial<WorkApi>) {
  function Tree() {
    return createElement(
      WorkShortcutsProvider,
      null,
      createElement(WorkspaceWorkProvider, { workspaceId: 'ws', enabled: true, api: api as WorkApi }, createElement(WorkSchedulesRoute)),
    );
  }
  mounted = await mount(Tree, {});
  await mounted.flush();
  await mounted.flush();
  await mounted.flush();
}

const $ = (testId: string, root: ParentNode = document) => root.querySelector(`[data-testid="${testId}"]`);
const $$ = (testId: string, root: ParentNode = document) => Array.from(root.querySelectorAll(`[data-testid="${testId}"]`));
const row = (id: number) => document.querySelector(`[data-schedule-id="${id}"]`) as HTMLElement;
/** A button of the open dialog, by its words. */
const dialogButton = (words: string) =>
  Array.from(document.querySelectorAll('[role="dialog"] button')).find((b) => b.textContent?.trim() === words) ?? null;
/** Open the menu of a schedule's row. */
async function openMenu(id: number) {
  const button = $('work-schedule-menu', row(id))!;
  // The key goes to the button that has the focus. With none, jsdom's first focus is a `blur` of the
  // window, which closes the menu.
  await act(async () => button.focus());
  await act(async () => {
    button.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
  });
}
/** Use an item of a schedule's menu. */
async function choose(id: number, testId: string) {
  await openMenu(id);
  await mounted!.click($(testId));
}
const toggle = (id: number) => $('work-schedule-on', row(id)) as HTMLButtonElement | null;
/** Open a line of the form: the agent, the branch, or the files and links. */
const openLine = (name: string) => mounted!.click($(`work-schedule-line-${name}`)?.querySelector('[aria-expanded]') ?? null);
/** The error under an input (its `Field`). */
const fieldError = (testId: string) => $(testId)?.closest('div')?.querySelector('[role="alert"]')?.textContent ?? null;

async function wait(check: () => void) {
  await vi.waitFor(async () => {
    await mounted?.flush();
    check();
  });
}

/** The items of the menu that change a schedule. */
const CONTROLS = ['work-schedule-edit', 'work-schedule-run', 'work-schedule-hand-over-open', 'work-schedule-delete'];

describe('the list', () => {
  it('shows each schedule: title, project, times, next run, last run with its task, paused reason, owner', async () => {
    const { api } = fakeApi(
      [
        fakeSchedule(1, {
          title: 'Nightly checks',
          cron: '0 3 * * *',
          timezone: 'Europe/Paris',
          next_run: '2026-12-09T02:00:00Z',
          last_run: { due: AT, at: AT, outcome: 'created #7', task_id: 7 },
          latest_task: 7,
          owner_name: 'Ada',
        }),
        fakeSchedule(2, { project_id: 2, paused: true, paused_reason: 'owner lost', next_run: null, owner_is_you: true }),
      ],
      VIEWER_PROJECT,
    );
    await render(api);

    const first = row(1);
    expect(first.textContent).toContain('Nightly checks');
    expect(first.textContent).toContain('Site');
    expect($('work-schedule-times', first)?.textContent).toBe('Every day at 03:00Paris time');
    expect(first.querySelector('[title="Europe/Paris"]')).not.toBeNull();
    expect($('work-schedule-next', first)?.textContent).toContain('03:00');
    expect($('work-schedule-last', first)?.querySelector('[data-state-sign]')?.getAttribute('data-state-sign')).toBe('done');
    const task = $('work-schedule-task', first) as HTMLAnchorElement;
    expect(task.getAttribute('href')).toBe('/workspace/ws/work/tasks/7');
    expect(task.textContent).toBe('Made #7 · Review');
    expect(first.textContent).toContain('Ada');
    // The tasks it shows are read by id, not the whole board.
    expect(api.board).toHaveBeenCalledWith('ws', { taskIds: [7] });

    const second = row(2);
    expect($('work-schedule-next', second)?.textContent).toContain('Paused');
    const stopped = $('work-schedule-paused', second)!;
    expect(stopped.textContent).toContain('no longer works on this project');
    // It waits for someone who may hand it over: not for this reader.
    expect(stopped.querySelector('[data-state-sign]')?.getAttribute('data-state-sign')).toBe('wait');
    expect(stopped.querySelector('button')).toBeNull();
    expect(second.textContent).toContain('You');
    expect($('work-schedule-last', second)?.textContent).toContain('Not yet');
  });

  it('gives a Viewer no control that changes a schedule', async () => {
    const { api } = fakeApi(
      [
        fakeSchedule(1, { allowed: ['GetSchedule'] }),
        fakeSchedule(2, { allowed: ['GetSchedule'], paused: true, files: [fakeFile(5, 2)] }),
      ],
      VIEWER_PROJECT,
    );
    await render(api);

    expect($$('work-schedule-row')).toHaveLength(2);
    expect([toggle(1), toggle(2), $('work-schedule-open')]).toEqual([null, null, null]);
    expect($('work-new-schedule')).toBeNull();
    await mounted!.click(row(1));
    expect($('work-schedule-form')).toBeNull();
    // The files of a schedule are a read: a Viewer downloads them, and changes nothing there.
    expect($('work-schedule-menu', row(1))).toBeNull();
    await openMenu(2);
    for (const control of CONTROLS) expect($(control)).toBeNull();
    await mounted!.click($('work-schedule-files-open'));
    expect($('work-schedule-files')).not.toBeNull();
    expect($('work-schedule-file-remove')).toBeNull();
    expect($('work-schedule-file-input')).toBeNull();
  });

  it('says "Paused" in a narrow row too, where the next run has no column', async () => {
    const reader = { allowed: ['GetSchedule'], next_run: null, paused: true };
    const { api } = fakeApi([fakeSchedule(1, { allowed: ['GetSchedule'] }), fakeSchedule(2, reader), fakeSchedule(3, { ...reader, paused_reason: 'owner lost' })], VIEWER_PROJECT);
    await render(api);
    const narrow = (id: number) => $('work-schedule-narrow', row(id))?.textContent;
    expect(narrow(1)).not.toContain('Paused');
    expect(narrow(2)).toMatch(/^Paused · /);
    expect($('work-schedule-times', row(2))?.querySelector('.work-schedules-beside')?.textContent).toBe('Paused · ');
    // The note under this row says it, with the reason.
    expect(narrow(3)).not.toContain('Paused');
    expect($('work-schedule-paused', row(3))?.textContent).toContain('Paused');
  });

  it('gives an admin every control', async () => {
    const { api } = fakeApi([fakeSchedule(1, { allowed: ADMIN_SCHEDULE })], ADMIN_PROJECT);
    await render(api);
    expect(toggle(1)?.getAttribute('aria-checked')).toBe('true');
    await openMenu(1);
    for (const control of [...CONTROLS, 'work-schedule-files-open']) expect($(control)).not.toBeNull();
    expect($('work-new-schedule')).not.toBeNull();
  });

  it('says when the list may not be read', async () => {
    const { api } = fakeApi([], VIEWER_PROJECT);
    api.schedules.mockRejectedValueOnce(new WorkApiError('forbidden', 403, 'no'));
    await render(api);
    expect(document.body.textContent).toContain('You may not see the schedules of this workspace.');
  });

  it('keeps the last copy after a failed read, with "Try again"', async () => {
    const { api } = fakeApi([fakeSchedule(1, { title: 'Nightly' })], VIEWER_PROJECT);
    await render(api);
    api.schedules.mockRejectedValueOnce(new WorkApiError('unavailable', 503, 'The board does not answer.'));
    await act(async () => live.onSync!('reset'));
    await wait(() => expect(document.querySelector('[role="alert"]')?.textContent).toContain('The board does not answer.'));
    expect(row(1).textContent).toContain('Nightly');
    await mounted!.click(document.querySelector('[data-action="retry"]'));
    await wait(() => expect(document.querySelector('[role="alert"]')).toBeNull());
  });

  it('says an expression that has no words as it is', async () => {
    const { api } = fakeApi([fakeSchedule(1, { cron: '0 0 1 * 1' })], VIEWER_PROJECT);
    await render(api);
    expect($('work-schedule-times', row(1))?.querySelector('[dir="ltr"]')?.textContent).toBe('0 0 1 * 1');
  });

  it('a schedule that the service paused: the reason on its row, "Hand over", and no switch nor run before that', async () => {
    const { api } = fakeApi([fakeSchedule(1, { allowed: ADMIN_SCHEDULE, paused: true, paused_reason: 'owner lost', next_run: null })], ADMIN_PROJECT);
    await render(api);
    const stopped = $('work-schedule-paused', row(1))!;
    expect(stopped.querySelector('[data-state-sign]')?.getAttribute('data-state-sign')).toBe('need');
    await mounted!.click(toggle(1));
    expect(api.resumeSchedule).not.toHaveBeenCalled();
    expect(toggle(1)?.getAttribute('aria-disabled')).toBe('true');
    expect(document.getElementById(toggle(1)!.getAttribute('aria-describedby')!)?.textContent).toContain('no longer works on this project');
    await openMenu(1);
    expect($('work-schedule-run')?.getAttribute('aria-disabled')).toBe('true');
    await mounted!.click(stopped.querySelector('button'));
    expect($('work-schedule-hand-over')).not.toBeNull();
  });
});

describe('live updates', () => {
  it('reads a schedule a change names, removes a deleted one, and reads all again on a sync', async () => {
    const { api, state } = fakeApi([fakeSchedule(1, { title: 'Old' }), fakeSchedule(2)], VIEWER_PROJECT);
    await render(api);
    expect(live.onChange).not.toBeNull();

    state.schedules = [fakeSchedule(1, { title: 'New', version: 2 }), fakeSchedule(2)];
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'schedules', id: '1:1', version: 2 }] });
    });
    await wait(() => expect(row(1).textContent).toContain('New'));
    expect(api.schedule).toHaveBeenCalledWith(1);

    // A delete reads the schedule again: a 404 takes it off the list.
    state.schedules = [fakeSchedule(1, { title: 'New', version: 2 })];
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'schedules', id: '1:2', deleted: true }] });
    });
    await wait(() => expect(row(2)).toBeNull());
    expect(api.schedule).toHaveBeenCalledWith(2);

    const reads = api.schedules.mock.calls.length;
    state.schedules = [fakeSchedule(1, { title: 'New', version: 2 }), fakeSchedule(3, { title: 'Made elsewhere' })];
    await act(async () => live.onSync!('reset'));
    await wait(() => expect(row(3)?.textContent).toContain('Made elsewhere'));
    expect(api.schedules.mock.calls.length).toBeGreaterThan(reads);
  });

  it("reads the list again when a project's or the workspace's documents changed as a whole", async () => {
    const { api, state } = fakeApi([fakeSchedule(1, { title: 'Old' }), fakeSchedule(2)], VIEWER_PROJECT);
    await render(api);
    const reads = api.schedules.mock.calls.length;

    state.schedules = [fakeSchedule(1, { title: 'New', next_run: '2026-12-09T09:00:00Z', version: 2 }), fakeSchedule(2)];
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [], all: true });
    });
    await wait(() => expect(row(1).textContent).toContain('New'));
    expect(api.schedules.mock.calls.length).toBe(reads + 1);

    state.schedules = [fakeSchedule(1, { title: 'New', version: 2 }), fakeSchedule(2, { title: 'Renamed', version: 2 })];
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: null, documents: [], all: true });
    });
    await wait(() => expect(row(2).textContent).toContain('Renamed'));
    expect(api.schedules.mock.calls.length).toBe(reads + 2);
    expect(api.schedule).not.toHaveBeenCalled();
  });

  it('shows a new run of a schedule, and reads its task again when the task changes', async () => {
    const { api, state } = fakeApi([fakeSchedule(1)], VIEWER_PROJECT);
    await render(api);

    state.schedules = [
      fakeSchedule(1, {
        version: 2,
        latest_task: 7,
        last_run: { due: AT, at: AT, outcome: 'skipped: #7 still open', task_id: 7 },
      }),
    ];
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'schedules', id: '1:1', version: 2 }] });
    });
    await wait(() => expect($('work-schedule-last', row(1))?.textContent).toContain('Skipped, the last task is open'));
    expect($('work-schedule-task', row(1))?.getAttribute('href')).toBe('/workspace/ws/work/tasks/7');
    await wait(() => expect(api.board).toHaveBeenCalledWith('ws', { taskIds: [7] }));

    state.schedules = [
      fakeSchedule(1, { version: 3, latest_task: 7, last_run: { due: AT, at: AT, outcome: 'created #7', task_id: 7 } }),
    ];
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'schedules', id: '1:1', version: 3 }] });
    });
    await wait(() => expect($('work-schedule-task', row(1))?.textContent).toBe('Made #7 · Review'));

    api.board.mockImplementation(async () => ({ tasks: [fakeTask(7, { stage: 'done' })], allowed: {} }));
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'task_cards', id: '7', version: 4 }] });
    });
    await wait(() => expect($('work-schedule-task', row(1))?.textContent).toBe('Made #7 · Done'));

    api.board.mockImplementation(async () => ({ tasks: [fakeTask(7, { stage: 'done', archived_at: AT, version: 5 })], allowed: {} }));
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'task_cards', id: '7', version: 5 }] });
    });
    await wait(() => expect($('work-schedule-task', row(1))?.textContent).toBe('Made #7 · archived'));
  });

  it('keeps a moved schedule (its dialog stays open) and shows its changes after the move', async () => {
    const stored = fakeSchedule(1, { title: 'Nightly', project_id: 1, allowed: ADMIN_SCHEDULE, version: 3 });
    const { api, state } = fakeApi([stored, fakeSchedule(2)], ADMIN_PROJECT);
    await render(api);
    await choose(1, 'work-schedule-files-open');
    await wait(() => expect($('work-schedule-files')).not.toBeNull());

    // The move: the new project's document, then the old one's delete, both heard before a read ends.
    state.schedules = [{ ...stored, project_id: 2, version: 4 }, fakeSchedule(2)];
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 2, documents: [{ collection: 'schedules', id: '2:1', version: 1 }] });
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'schedules', id: '1:1', deleted: true }] });
    });
    await wait(() => expect(row(1)?.textContent).toContain('App'));
    expect($('work-schedule-files')).not.toBeNull();

    // The new document's version (2) is lower than the schedule's (5): the change still shows.
    state.schedules = [
      { ...stored, project_id: 2, version: 5, latest_task: 8, last_run: { due: AT, at: AT, outcome: 'created #8', task_id: 8 } },
      fakeSchedule(2),
    ];
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 2, documents: [{ collection: 'schedules', id: '2:1', version: 2 }] });
    });
    await wait(() => expect($('work-schedule-last', row(1))?.textContent).toContain('Made #8'));

    // The sweep's delete of a copy a stopped move left: the schedule stays.
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'schedules', id: '1:1', deleted: true }] });
    });
    await mounted!.flush();
    await mounted!.flush();
    expect(row(1)).not.toBeNull();
  });

  it('does not bring back a schedule deleted while a read of it was on the way', async () => {
    const { api } = fakeApi([fakeSchedule(1, { allowed: ADMIN_SCHEDULE }), fakeSchedule(2, { allowed: ADMIN_SCHEDULE })], ADMIN_PROJECT);
    await render(api);
    let answer: (schedule: Schedule) => void = () => undefined;
    api.schedule.mockImplementationOnce(() => new Promise<Schedule>((resolve) => (answer = resolve)));
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'schedules', id: '1:1', version: 2 }] });
    });
    await choose(1, 'work-schedule-delete');
    await mounted!.click(dialogButton('Delete'));
    await wait(() => expect(row(1)).toBeNull());

    await act(async () => answer(fakeSchedule(1, { allowed: ADMIN_SCHEDULE, version: 2 })));
    await mounted!.flush();
    expect(row(1)).toBeNull();
    // Its own delete's change reads nothing again.
    const reads = api.schedule.mock.calls.length;
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'schedules', id: '1:1', deleted: true }] });
    });
    expect(api.schedule.mock.calls.length).toBe(reads);
    expect(row(2)).not.toBeNull();
  });

  it('merges a list read that began before a write: no older copy, no loss of a schedule made meanwhile', async () => {
    const { api, state } = fakeApi([fakeSchedule(1, { allowed: ADMIN_SCHEDULE })], ADMIN_PROJECT);
    await render(api);
    let answer: (list: { items: Schedule[] }) => void = () => undefined;
    api.schedules.mockImplementationOnce(() => new Promise<{ items: Schedule[] }>((resolve) => (answer = resolve)));
    await act(async () => live.onSync!('reset'));
    expect(api.schedules).toHaveBeenCalledTimes(2);

    await mounted!.click(toggle(1));
    await wait(() => expect($('work-schedule-next', row(1))?.textContent).toContain('Paused'));
    state.schedules = [...state.schedules, fakeSchedule(3, { title: 'Made meanwhile' })];
    await act(async () => {
      live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'schedules', id: '1:3', version: 1 }] });
    });
    await wait(() => expect(row(3)?.textContent).toContain('Made meanwhile'));

    // The list as it was when the read began.
    await act(async () => answer({ items: [fakeSchedule(1, { allowed: ADMIN_SCHEDULE })] }));
    await mounted!.flush();
    expect($('work-schedule-next', row(1))?.textContent).toContain('Paused');
    expect(row(3)).not.toBeNull();
  });
});

describe('the form', () => {
  async function openNew(api: ReturnType<typeof fakeApi>['api']) {
    await render(api);
    await mounted!.click($('work-new-schedule'));
    await mounted!.flush();
  }

  it('previews the next 3 runs after a short delay while the person types, on the project chosen', async () => {
    const { api } = fakeApi([], ADMIN_PROJECT);
    api.previewSchedule.mockImplementation(async () => ({ due: [7, 8, 9].map((days) => inDays(days, 9)) }));
    await openNew(api);
    await mounted!.select($('work-schedule-project'), '2');
    await mounted!.click($('work-schedule-choice-cron'));
    await wait(() => expect(api.previewSchedule).toHaveBeenCalled());
    api.previewSchedule.mockClear();
    await mounted!.type($('work-schedule-cron'), '0 9 * *');
    await mounted!.type($('work-schedule-cron'), '0 9 * * 1');
    await mounted!.type($('work-schedule-timezone'), 'Europe/Paris');
    // Nothing is read while the person types.
    expect(api.previewSchedule).not.toHaveBeenCalled();
    await wait(() => expect(api.previewSchedule).toHaveBeenCalledTimes(1));
    expect(api.previewSchedule).toHaveBeenCalledWith(
      'ws',
      { cron: '0 9 * * 1', timezone: 'Europe/Paris', count: 3, projectId: 2 },
      expect.anything(),
    );
    await wait(() => expect($('work-schedule-preview')?.textContent).toMatch(/^Next runs: .*1[01]:00 · .*1[01]:00 · .*1[01]:00$/));
  }, PREVIEW_DELAY_MS * 10);

  it("clears the start column when the project changes on the project's workflow", async () => {
    const { api } = fakeApi([], ADMIN_PROJECT);
    await openNew(api);
    await mounted!.select($('work-schedule-project'), '1');
    const stage = $('work-schedule-stage') as HTMLSelectElement;
    const column = Array.from(stage.options).find((o) => o.value !== '')!.value;
    await mounted!.select(stage, column);
    expect(($('work-schedule-stage') as HTMLSelectElement).value).toBe(column);
    await mounted!.select($('work-schedule-project'), '2');
    expect(($('work-schedule-stage') as HTMLSelectElement).value).toBe('');
  });

  it("shows a move's workflow and start column as the move makes them, and sends those the person chooses", async () => {
    const stored = fakeSchedule(1, { project_id: 1, workflow_id: 1, stage: 'review', allowed: ADMIN_SCHEDULE, version: 3 });
    const { api } = fakeApi([stored], ADMIN_PROJECT);
    api.updateSchedule.mockImplementation(async () => ({ ...stored, project_id: 2, version: 4 }));
    await render(api);
    await choose(1, 'work-schedule-edit');
    await mounted!.flush();
    await openLine('agent');
    const workflow = () => ($('work-schedule-workflow') as HTMLSelectElement).value;
    const stage = () => ($('work-schedule-stage') as HTMLSelectElement).value;
    expect([workflow(), stage()]).toEqual(['1', 'review']);

    // Another project: its own workflow, from its first column.
    await mounted!.select($('work-schedule-project'), '2');
    expect([workflow(), stage()]).toEqual(['', '']);
    // Back in its project: the schedule's again.
    await mounted!.select($('work-schedule-project'), '1');
    expect([workflow(), stage()]).toEqual(['1', 'review']);

    // The move, with the workflow and the column chosen again: they go with it.
    await mounted!.select($('work-schedule-project'), '2');
    await mounted!.select($('work-schedule-workflow'), '1');
    await mounted!.select($('work-schedule-stage'), 'review');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(api.updateSchedule).toHaveBeenCalled());
    expect(api.updateSchedule).toHaveBeenCalledWith(1, { project_id: 2, workflow_id: 1, stage: 'review', version: 3 });
  });

  it("sends a move without a workflow or a column when the person keeps the project's", async () => {
    const stored = fakeSchedule(1, { project_id: 1, workflow_id: 1, stage: 'review', allowed: ADMIN_SCHEDULE, version: 3 });
    const { api } = fakeApi([stored], ADMIN_PROJECT);
    api.updateSchedule.mockImplementation(async () => ({ ...stored, project_id: 2, stage: null, version: 4 }));
    await render(api);
    await choose(1, 'work-schedule-edit');
    await mounted!.flush();
    await mounted!.select($('work-schedule-project'), '2');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(api.updateSchedule).toHaveBeenCalled());
    expect(api.updateSchedule).toHaveBeenCalledWith(1, { project_id: 2, clear: ['workflow_id', 'stage'], version: 3 });
  });

  it("shows a preview's 422 on its field, and no due times for a 403", async () => {
    const { api } = fakeApi([], ADMIN_PROJECT);
    api.previewSchedule.mockRejectedValue(new WorkApiError('invalid', 422, 'Hour 25 is out of range', { field: 'cron' }));
    await openNew(api);
    await mounted!.click($('work-schedule-choice-cron'));
    await mounted!.type($('work-schedule-cron'), '0 25 * * *');
    await wait(() => expect(fieldError('work-schedule-cron')).toBe('Hour 25 is out of range'));
    expect($('work-schedule-preview')).toBeNull();

    api.previewSchedule.mockRejectedValue(new WorkApiError('forbidden', 403, 'no'));
    api.previewSchedule.mockClear();
    await mounted!.type($('work-schedule-cron'), '0 5 * * *');
    await wait(() => expect(api.previewSchedule).toHaveBeenCalledTimes(1));
    await mounted!.flush();
    expect($('work-schedule-preview')).toBeNull();
    expect(fieldError('work-schedule-cron')).toBeNull();
    // The form still works.
    await mounted!.select($('work-schedule-project'), '1');
    await mounted!.type($('work-schedule-title'), 'Morning');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(api.createSchedule).toHaveBeenCalled());
  }, PREVIEW_DELAY_MS * 20);

  it('makes a schedule, and it shows in the list', async () => {
    const { api } = fakeApi([], ADMIN_PROJECT);
    await openNew(api);
    // Nothing is sent without a project and a title.
    await mounted!.click($('work-schedule-save'));
    expect(api.createSchedule).not.toHaveBeenCalled();
    expect(fieldError('work-schedule-title')).toBe('Give it a title.');

    await mounted!.select($('work-schedule-project'), '1');
    await mounted!.type($('work-schedule-title'), 'Nightly checks');
    await mounted!.click($('work-schedule-choice-day'));
    await mounted!.type($('work-schedule-time'), '03:00');
    await mounted!.type($('work-schedule-timezone'), 'UTC');
    await mounted!.select($('work-schedule-stage'), 'scoping');
    await openLine('agent');
    await wait(() => expect(($('work-schedule-provider') as HTMLSelectElement).options.length).toBe(2));
    await mounted!.select($('work-schedule-provider'), 'claude-code');
    await mounted!.select($('work-schedule-effort'), 'high');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(row(50)).not.toBeNull());
    expect(api.createSchedule).toHaveBeenCalledWith(1, {
      title: 'Nightly checks',
      cron: '0 3 * * *',
      timezone: 'UTC',
      description: '',
      links: [],
      lands: true,
      new_branch: false,
      stage: 'scoping',
      choice: { provider: 'claude-code', model: null, effort: 'high' },
    });
    expect($('work-schedule-form')).toBeNull();
  });

  it("shows a save's 422 on the field it names, else under the form", async () => {
    const { api } = fakeApi([], ADMIN_PROJECT);
    api.createSchedule
      .mockRejectedValueOnce(new WorkApiError('invalid', 422, 'Unknown time zone Mars/Base', { field: 'timezone' }))
      .mockRejectedValueOnce(new WorkApiError('invalid', 422, 'Column review is not in the workflow'));
    await openNew(api);
    await mounted!.select($('work-schedule-project'), '1');
    await mounted!.type($('work-schedule-title'), 'Nightly');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(fieldError('work-schedule-timezone')).toBe('Unknown time zone Mars/Base'));
    expect($('work-schedule-problem')).toBeNull();

    await mounted!.click($('work-schedule-save'));
    await wait(() => expect($('work-schedule-problem')?.textContent).toBe('Column review is not in the workflow'));
    expect($('work-schedule-form')).not.toBeNull();
  });

  it('changes a schedule with the version read; after a 409 it reads it again and keeps the values', async () => {
    const stored = fakeSchedule(1, { title: 'Nightly', allowed: ADMIN_SCHEDULE, version: 3 });
    const { api, state } = fakeApi([stored], ADMIN_PROJECT);
    api.updateSchedule
      .mockImplementationOnce(async () => {
        state.schedules = [{ ...stored, description: 'Theirs', cron: '0 6 * * *', version: 4 }];
        throw new WorkApiError('conflict', 409, 'changed', { code: 'CONFLICT', version: 4 });
      })
      .mockImplementationOnce(async () => ({ ...stored, title: 'Nightly run', version: 5 }));
    await render(api);
    await choose(1, 'work-schedule-edit');
    await mounted!.flush();
    await mounted!.type($('work-schedule-title'), 'Nightly run');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect($('work-schedule-problem')?.textContent).toContain('Someone changed this schedule'));
    expect(api.updateSchedule).toHaveBeenNthCalledWith(1, 1, { title: 'Nightly run', version: 3 });

    await wait(() => expect(api.schedule).toHaveBeenCalledWith(1));
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(row(1).textContent).toContain('Nightly run'));
    // On the stored schedule: only my title goes; their description and cron stay.
    expect(api.updateSchedule).toHaveBeenNthCalledWith(2, 1, { title: 'Nightly run', version: 4 });
  });
});

describe('the times in the form', () => {
  /** Open a stored schedule, and say what a save sends. */
  async function openStored(extra: Partial<Schedule>) {
    const stored = fakeSchedule(1, { title: 'Nightly', allowed: ADMIN_SCHEDULE, version: 3, ...extra });
    const { api } = fakeApi([stored], ADMIN_PROJECT);
    api.updateSchedule.mockImplementation(async () => ({ ...stored, version: 4 }));
    await render(api);
    await choose(1, 'work-schedule-edit');
    await mounted!.flush();
    return {
      api,
      saved: async () => {
        await mounted!.click($('work-schedule-save'));
        await wait(() => expect(api.updateSchedule).toHaveBeenCalled());
        return (api.updateSchedule.mock.calls[0] as unknown[])[1];
      },
    };
  }
  const pressed = () =>
    $$('work-schedule-choices')[0].querySelector('[aria-pressed="true"]')?.getAttribute('data-testid')?.replace('work-schedule-choice-', '');
  const cannotSave = () => ($('work-schedule-save') as HTMLButtonElement).disabled;

  it.each(['00 07 * * mon-fri', '@daily', '0 0 1 * 1', '0 9-18 * * *'])('never sends %s when only the title changes', async (cron) => {
    const { saved } = await openStored({ cron });
    await mounted!.type($('work-schedule-title'), 'Renamed');
    expect(await saved()).toEqual({ title: 'Renamed', version: 3 });
  });

  it.each([
    ['00 07 * * mon-fri', 'week', 'weekday'],
    ['@daily', 'month', 'day'],
    ['0 0 1 * 1', 'day', 'cron'],
  ])('%s: to %s and back to %s is no change', async (cron, other, own) => {
    await openStored({ cron });
    expect(pressed()).toBe(own);
    await mounted!.click($(`work-schedule-choice-${other}`));
    expect(cannotSave()).toBe(false);
    await mounted!.click($(`work-schedule-choice-${own}`));
    expect(cannotSave()).toBe(true);
  });

  it('a choice that means the same as the stored text keeps that text', async () => {
    await openStored({ cron: '00 07 * * mon,thu' });
    await mounted!.type($('work-schedule-time'), '08:00');
    expect(cannotSave()).toBe(false);
    await mounted!.type($('work-schedule-time'), '07:00');
    expect(cannotSave()).toBe(true);
  });

  it('Week takes one day or more, and says so with none', async () => {
    const { api, saved } = await openStored({ cron: '0 6 * * 1' });
    await mounted!.click($('work-schedule-day-1'));
    await mounted!.click($('work-schedule-save'));
    expect(api.updateSchedule).not.toHaveBeenCalled();
    expect($('work-schedule-form')?.querySelector('[role="alert"]')?.textContent).toBe('Choose one day or more.');
    await wait(() => expect(document.activeElement).toBe($('work-schedule-day-1')));
    await mounted!.click($('work-schedule-day-4'));
    await mounted!.click($('work-schedule-day-0'));
    expect(await saved()).toEqual({ cron: '0 6 * * 0,4', version: 3 });
  });

  it('Month says that a short month has no run, from day 29', async () => {
    const { saved } = await openStored({ cron: '0 6 1 * *' });
    const form = () => $('work-schedule-form')!.textContent;
    await mounted!.type($('work-schedule-date'), '28');
    expect(form()).not.toContain('A month without this day has no run.');
    await mounted!.type($('work-schedule-date'), '29');
    expect(form()).toContain('A month without this day has no run.');
    expect(await saved()).toEqual({ cron: '0 6 29 * *', version: 3 });
  });

  it('Cron shows the text of the choice before it', async () => {
    await openStored({ cron: '0 6 * * 1' });
    await mounted!.click($('work-schedule-choice-day'));
    await mounted!.click($('work-schedule-choice-cron'));
    expect(($('work-schedule-cron') as HTMLInputElement).value).toBe('0 6 * * *');
  });

  it('reads the next runs at once after a choice', async () => {
    const { api } = await openStored({ cron: '0 6 * * 1' });
    await wait(() => expect(api.previewSchedule).toHaveBeenCalled());
    api.previewSchedule.mockClear();
    const before = Date.now();
    await mounted!.click($('work-schedule-choice-day'));
    await wait(() => expect(api.previewSchedule).toHaveBeenCalled());
    expect(Date.now() - before).toBeLessThan(PREVIEW_DELAY_MS);
  });

  it("after a 409, shows the stored times, and sends the person's own only", async () => {
    const { api } = await openStored({ cron: '0 6 * * 1' });
    api.updateSchedule.mockImplementationOnce(async () => {
      throw new WorkApiError('conflict', 409, 'changed', { code: 'CONFLICT', version: 4 });
    });
    api.schedule.mockImplementation(async () =>
      fakeSchedule(1, { title: 'Nightly', allowed: ADMIN_SCHEDULE, cron: '30 05 * * mon-fri', version: 4 }),
    );
    await mounted!.type($('work-schedule-title'), 'Renamed');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(pressed()).toBe('weekday'));
    expect(($('work-schedule-time') as HTMLInputElement).value).toBe('05:30');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(api.updateSchedule).toHaveBeenCalledTimes(2));
    expect(api.updateSchedule).toHaveBeenLastCalledWith(1, { title: 'Renamed', version: 4 });
  });
});

describe('the lines and the sheet of the form', () => {
  const line = (name: string) => $(`work-schedule-line-${name}`)?.querySelector('[aria-expanded]') ?? null;

  async function openOne(extra: Partial<Schedule> = {}) {
    const fake = fakeApi([fakeSchedule(1, { title: 'Nightly', allowed: ADMIN_SCHEDULE, version: 3, ...extra }), fakeSchedule(2, { allowed: ADMIN_SCHEDULE })], ADMIN_PROJECT);
    await render(fake.api);
    await mounted!.click($('work-schedule-open', row(1)));
    await mounted!.flush();
    return fake;
  }

  it('says the value of each closed line', async () => {
    await openOne();
    expect(line('agent')?.textContent).toBe('Agent: The workflow’s agent. The project’s workflow.');
    expect(line('branch')?.textContent).toBe('Branch: The work lands on the project’s default branch.');
    expect(line('files')?.textContent).toBe('Files and links: None');
  });

  it('says where the work of each task goes', async () => {
    await openOne({ target: 'release', links: ['https://a.example', 'https://b.example'], files: [fakeFile(5, 1)], choice: { provider: 'claude-code', model: 'opus', effort: 'high' }, workflow_id: 1 });
    await wait(() => expect(line('agent')?.textContent).toMatch(/^Agent: .+, opus, high\. The .+ workflow\.$/));
    expect(line('files')?.textContent).toBe('Files and links: 1 file, 2 links');
    expect(line('branch')?.textContent).toBe('Branch: The work lands on release.');
    await openLine('branch');
    await mounted!.click($('work-schedule-new-branch'));
    expect($('work-schedule-target')).toBeNull();
    expect(line('branch')?.textContent).toBe('Branch: The work lands on a new branch for each task, from the project’s default branch.');
    await mounted!.type($('work-schedule-new-from'), 'main');
    expect(line('branch')?.textContent).toBe('Branch: The work lands on a new branch for each task, from main.');
    await mounted!.click($('work-schedule-lands'));
    expect(line('branch')?.textContent).toBe('Branch: The work does not land.');
  });

  it('opens the line of a refused field, and goes to the field', async () => {
    const { api } = await openOne({ target: 'release' });
    api.updateSchedule.mockRejectedValueOnce(new WorkApiError('invalid', 422, 'No branch release', { field: 'target' }));
    await mounted!.type($('work-schedule-title'), 'Renamed');
    expect($('work-schedule-target')).toBeNull();
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(fieldError('work-schedule-target')).toBe('No branch release'));
    expect(document.activeElement).toBe($('work-schedule-target'));
  });

  it('leaves at once without changes, and the focus goes back to the row', async () => {
    await openOne();
    expect(document.activeElement).toBe($('work-schedule-form'));
    expect(row(1).hasAttribute('data-open')).toBe(true);
    await act(async () => {
      document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    });
    await wait(() => expect($('work-schedule-form')).toBeNull());
    await wait(() => expect(document.activeElement).toBe($('work-schedule-open', row(1))));
  });

  it('asks before changes are lost: the close button, Escape, another row, "New schedule"; Cancel does not', async () => {
    await openOne();
    await mounted!.type($('work-schedule-title'), 'Renamed');
    const unload = () => !window.dispatchEvent(new Event('beforeunload', { cancelable: true }));
    expect(unload()).toBe(true);
    const ways = [
      () => mounted!.click($('work-schedule-close')),
      () =>
        act(async () => {
          $('work-schedule-title')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
        }),
      () => mounted!.click($('work-schedule-open', row(2))),
      () => mounted!.click($('work-new-schedule')),
    ];
    for (const leave of ways) {
      await leave();
      await wait(() => expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Discard your changes?'));
      await mounted!.click(dialogButton('Cancel'));
      await wait(() => expect(document.querySelector('[role="dialog"]')).toBeNull());
      expect(($('work-schedule-title') as HTMLInputElement).value).toBe('Renamed');
    }
    await mounted!.click($('work-schedule-open', row(2)));
    await mounted!.click(dialogButton('Discard the changes'));
    await wait(() => expect(($('work-schedule-title') as HTMLInputElement).value).toBe('Schedule 2'));

    await mounted!.type($('work-schedule-title'), 'Again');
    await mounted!.click($('work-schedule-cancel'));
    await wait(() => expect($('work-schedule-form')).toBeNull());
    expect(unload()).toBe(false);
  });

  it('saves with Ctrl+Enter from a field', async () => {
    const { api } = await openOne();
    api.updateSchedule.mockImplementation(async () => fakeSchedule(1, { allowed: ADMIN_SCHEDULE, version: 4 }));
    await mounted!.type($('work-schedule-title'), 'Renamed');
    await act(async () => {
      $('work-schedule-title')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true, cancelable: true }));
    });
    await wait(() => expect(api.updateSchedule).toHaveBeenCalledWith(1, { title: 'Renamed', version: 3 }));
  });

  /** A promise that the test ends. */
  function held<T>() {
    let end!: (value: T) => void;
    let fail!: (error: unknown) => void;
    const promise = new Promise<T>((resolve, reject) => {
      end = resolve;
      fail = reject;
    });
    return { promise, end, fail };
  }
  const value = (testId: string) => ($(testId) as HTMLInputElement | null)?.value;
  const escape = (target: EventTarget) =>
    act(async () => {
      target.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    });
  /** Each way out of the form that the page decides on. */
  const WAYS: [string, () => Promise<unknown>][] = [
    ['another row', () => mounted!.click($('work-schedule-open', row(2)))],
    ['New schedule', () => mounted!.click($('work-new-schedule'))],
    ['n', () => act(async () => void document.body.dispatchEvent(new KeyboardEvent('keydown', { key: 'n', bubbles: true, cancelable: true })))],
    ['Escape outside', () => escape(document.body)],
    ['Escape in a field', () => escape($('work-schedule-title')!)],
  ];

  it('keeps what the person types while the schedule is read again after a 409', async () => {
    const { api } = await openOne();
    const read = held<Schedule>();
    api.updateSchedule.mockRejectedValueOnce(new WorkApiError('conflict', 409, 'changed', { code: 'CONFLICT', version: 4 }));
    api.schedule.mockImplementationOnce(() => read.promise);
    await mounted!.type($('work-schedule-title'), 'Renamed');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(api.schedule).toHaveBeenCalled());
    await mounted!.type($('work-schedule-description'), 'Typed during the read');
    await act(async () => read.end(fakeSchedule(1, { allowed: ADMIN_SCHEDULE, title: 'Nightly', timezone: 'Asia/Tokyo', version: 4 })));
    await wait(() => expect(value('work-schedule-timezone')).toBe('Asia/Tokyo'));
    expect([value('work-schedule-title'), value('work-schedule-description')]).toEqual(['Renamed', 'Typed during the read']);
    api.updateSchedule.mockImplementation(async () => fakeSchedule(1, { allowed: ADMIN_SCHEDULE, version: 5 }));
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(api.updateSchedule).toHaveBeenLastCalledWith(1, { title: 'Renamed', description: 'Typed during the read', version: 4 }));
  });

  it('keeps the times that the person chooses while the schedule is read again after a 409', async () => {
    const { api } = await openOne({ cron: '0 6 * * *' });
    const read = held<Schedule>();
    api.updateSchedule.mockRejectedValueOnce(new WorkApiError('conflict', 409, 'changed', { code: 'CONFLICT', version: 4 }));
    api.schedule.mockImplementationOnce(() => read.promise);
    await mounted!.type($('work-schedule-title'), 'Renamed');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(api.schedule).toHaveBeenCalled());
    await mounted!.type($('work-schedule-time'), '08:15');
    await act(async () => read.end(fakeSchedule(1, { allowed: ADMIN_SCHEDULE, title: 'Nightly', cron: '0 9 * * *', timezone: 'Asia/Tokyo', version: 4 })));
    await wait(() => expect(value('work-schedule-timezone')).toBe('Asia/Tokyo'));
    expect(value('work-schedule-time')).toBe('08:15');
  });

  it('stays open with what the person typed during a save that ends well', async () => {
    const { api } = await openOne();
    const save = held<Schedule>();
    api.updateSchedule.mockImplementationOnce(() => save.promise);
    await mounted!.type($('work-schedule-title'), 'Renamed');
    await mounted!.click($('work-schedule-save'));
    await mounted!.type($('work-schedule-description'), 'And this');
    await act(async () => save.end(fakeSchedule(1, { allowed: ADMIN_SCHEDULE, title: 'Renamed', version: 4 })));
    await wait(() => expect(($('work-schedule-save') as HTMLButtonElement).disabled).toBe(false));
    expect(value('work-schedule-description')).toBe('And this');
    api.updateSchedule.mockImplementation(async () => fakeSchedule(1, { allowed: ADMIN_SCHEDULE, version: 5 }));
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect($('work-schedule-form')).toBeNull());
    expect(api.updateSchedule).toHaveBeenLastCalledWith(1, { description: 'And this', version: 4 });
  });

  it('keeps a title and times that the person puts back during a save that ends well', async () => {
    const { api } = await openOne({ cron: '0 6 * * *' });
    const save = held<Schedule>();
    api.updateSchedule.mockImplementationOnce(() => save.promise);
    await mounted!.type($('work-schedule-title'), 'Renamed');
    await mounted!.type($('work-schedule-time'), '08:15');
    await mounted!.type($('work-schedule-description'), 'Sent');
    await mounted!.click($('work-schedule-save'));
    expect(api.updateSchedule).toHaveBeenLastCalledWith(1, { title: 'Renamed', cron: '15 8 * * *', description: 'Sent', version: 3 });
    await mounted!.type($('work-schedule-title'), 'Nightly');
    await mounted!.type($('work-schedule-time'), '06:00');
    await act(async () =>
      save.end(fakeSchedule(1, { allowed: ADMIN_SCHEDULE, title: 'Renamed', cron: '15 8 * * *', description: 'Sent', version: 4 })),
    );
    await wait(() => expect(($('work-schedule-save') as HTMLButtonElement).disabled).toBe(false));
    expect(['title', 'time', 'description'].map((name) => value(`work-schedule-${name}`))).toEqual(['Nightly', '06:00', 'Sent']);
    api.updateSchedule.mockImplementation(async () => fakeSchedule(1, { allowed: ADMIN_SCHEDULE, version: 5 }));
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(api.updateSchedule).toHaveBeenLastCalledWith(1, { title: 'Nightly', cron: '0 6 * * *', version: 4 }));
  });

  it('shows the stored times after a save when only another field changed during it', async () => {
    const { api } = await openOne({ cron: '0 6 * * *' });
    const save = held<Schedule>();
    api.updateSchedule.mockImplementationOnce(() => save.promise);
    await mounted!.type($('work-schedule-title'), 'Renamed');
    await mounted!.click($('work-schedule-save'));
    await mounted!.type($('work-schedule-description'), 'Later');
    await act(async () => save.end(fakeSchedule(1, { allowed: ADMIN_SCHEDULE, title: 'Renamed', cron: '30 9 * * *', version: 4 })));
    await wait(() => expect(value('work-schedule-time')).toBe('09:30'));
    expect(value('work-schedule-description')).toBe('Later');
  });

  it.each(WAYS)('does not leave during a save, nor ask: %s', async (_name, leave) => {
    const { api } = await openOne();
    const save = held<Schedule>();
    api.updateSchedule.mockImplementationOnce(() => save.promise);
    await mounted!.type($('work-schedule-title'), 'Renamed');
    await mounted!.click($('work-schedule-save'));
    await leave();
    await mounted!.flush();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(value('work-schedule-title')).toBe('Renamed');
    // The save fails: its words are in the form. Then the person may leave again.
    await act(async () => save.fail(new WorkApiError('unavailable', 503, 'The work service does not answer.')));
    await wait(() => expect($('work-schedule-problem')?.textContent).toContain('does not answer'));
    await leave();
    await wait(() => expect(document.querySelector('[role="dialog"]')?.textContent).toContain('Discard your changes?'));
  });

  it.each(WAYS)('does not leave while a file is on its way, and says that it failed: %s', async (_name, leave) => {
    const { api } = await openOne();
    const upload = held<object>();
    api.addScheduleFile.mockImplementationOnce(() => upload.promise);
    await openLine('files');
    const input = $('work-schedule-file-input')!;
    Object.defineProperty(input, 'files', { value: [new File(['a'], 'a.txt'), new File(['b'], 'b.txt')], configurable: true });
    await act(async () => {
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect(['work-schedule-close', 'work-schedule-cancel', 'work-schedule-save'].map((id) => ($(id) as HTMLButtonElement).disabled)).toEqual([true, true, true]);
    await leave();
    // Nor does its line close: what fails shows there.
    await openLine('files');
    await mounted!.flush();
    expect(line('files')?.getAttribute('aria-expanded')).toBe('true');
    expect(value('work-schedule-title')).toBe('Nightly');
    expect(window.dispatchEvent(new Event('beforeunload', { cancelable: true }))).toBe(false);
    await act(async () => upload.fail(new WorkApiError('unavailable', 503, 'No storage')));
    await wait(() => expect($('work-schedule-files-problem')?.textContent).toBe('2 files were not added to Nightly: a.txt, b.txt. No storage'));
    expect(api.addScheduleFile).toHaveBeenCalledTimes(1);
    await wait(() => expect(($('work-schedule-close') as HTMLButtonElement).disabled).toBe(false));
    await leave();
    await wait(() => expect(value('work-schedule-title')).not.toBe('Nightly'));
  });

  it('takes a change of the row beside it, and keeps what the person wrote', async () => {
    const { api } = await openOne();
    api.updateSchedule.mockImplementation(async () => fakeSchedule(1, { allowed: ADMIN_SCHEDULE, version: 10 }));
    await mounted!.type($('work-schedule-title'), 'Renamed');
    await mounted!.click(toggle(1));
    await wait(() => expect(toggle(1)?.getAttribute('aria-checked')).toBe('false'));
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect(api.updateSchedule).toHaveBeenCalledWith(1, { title: 'Renamed', version: 9 }));
  });

  it('sends the files of a new schedule after it is made; one that fails is named, and the schedule stays', async () => {
    const { api } = fakeApi([], ADMIN_PROJECT);
    const failed = vi.spyOn(toast, 'error');
    api.addScheduleFile.mockResolvedValueOnce({}).mockRejectedValueOnce(new WorkApiError('unavailable', 503, 'No storage'));
    await render(api);
    await mounted!.click($('work-new-schedule'));
    await mounted!.select($('work-schedule-project'), '1');
    await mounted!.type($('work-schedule-title'), 'Nightly');
    await openLine('files');
    const input = $('work-schedule-new-files')!;
    Object.defineProperty(input, 'files', { value: [new File(['a'], 'a.txt'), new File(['b'], 'b.txt')], configurable: true });
    await act(async () => {
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect(line('files')?.textContent).toBe('Files and links: 2 files');
    await mounted!.click($('work-schedule-save'));
    await wait(() => expect($('work-schedule-form')).toBeNull());
    expect(api.addScheduleFile.mock.calls.map((call) => (call as unknown[]).slice(0, 2))).toEqual([[50, 'a.txt'], [50, 'b.txt']]);
    expect(failed).toHaveBeenCalledWith('1 file was not added to Nightly', 'b.txt. No storage');
    expect(row(50)).not.toBeNull();
  });
});

describe('the actions', () => {
  it('links to the open task when run now is busy', async () => {
    const { api } = fakeApi([fakeSchedule(1, { allowed: ADMIN_SCHEDULE })], ADMIN_PROJECT);
    api.runSchedule.mockRejectedValueOnce(new WorkApiError('conflict', 409, 'busy', { code: 'BUSY', taskId: 12 }));
    await render(api);
    await choose(1, 'work-schedule-run');
    await wait(() => expect($('work-schedule-busy')?.textContent).toContain('the last task is open'));
    expect($('work-schedule-busy')?.querySelector('a')?.getAttribute('href')).toBe('/workspace/ws/work/tasks/12');
  });

  it('says that run now is busy when the answer names no task', async () => {
    const { api } = fakeApi([fakeSchedule(1, { allowed: ADMIN_SCHEDULE })], ADMIN_PROJECT);
    api.runSchedule.mockRejectedValueOnce(new WorkApiError('conflict', 409, 'busy', { code: 'BUSY' }));
    await render(api);
    await choose(1, 'work-schedule-run');
    await wait(() => expect($('work-schedule-busy')?.textContent).toContain('the last task is open'));
    expect($('work-schedule-busy')?.querySelector('a')).toBeNull();
  });

  it('reads the schedule again after a refused run, and says why', async () => {
    const { api, state } = fakeApi([fakeSchedule(1, { allowed: ADMIN_SCHEDULE })], ADMIN_PROJECT);
    const failed = vi.spyOn(toast, 'error');
    api.runSchedule.mockImplementationOnce(async () => {
      state.schedules = [
        fakeSchedule(1, {
          allowed: ADMIN_SCHEDULE,
          version: 2,
          last_run: { due: AT, at: AT, outcome: 'failed: no column review', task_id: null },
        }),
      ];
      throw new WorkApiError('invalid', 422, 'no column review');
    });
    await render(api);
    await choose(1, 'work-schedule-run');
    await wait(() => expect($('work-schedule-last', row(1))?.textContent).toContain('Failed: no column review'));
    expect(failed).toHaveBeenCalledWith('Schedule 1: not done', 'no column review');
  });

  it('pauses, and says why a resume is refused', async () => {
    const { api } = fakeApi([fakeSchedule(1, { allowed: ADMIN_SCHEDULE })], ADMIN_PROJECT);
    const failed = vi.spyOn(toast, 'error');
    await render(api);
    await mounted!.click(toggle(1));
    await wait(() => expect(toggle(1)?.getAttribute('aria-checked')).toBe('false'));
    expect(api.pauseSchedule).toHaveBeenCalledWith(1);

    api.resumeSchedule.mockRejectedValueOnce(new WorkApiError('invalid', 422, 'Its owner does not work on project 1'));
    await mounted!.click(toggle(1));
    await wait(() => expect(failed).toHaveBeenCalledWith('Schedule 1: not done', 'Its owner does not work on project 1'));
  });

  it('deletes after a confirmation, and keeps the dialog open with the reason of a refusal', async () => {
    const { api } = fakeApi([fakeSchedule(1, { allowed: ADMIN_SCHEDULE }), fakeSchedule(2, { allowed: ADMIN_SCHEDULE })], ADMIN_PROJECT);
    await render(api);
    await choose(1, 'work-schedule-delete');
    expect(api.deleteSchedule).not.toHaveBeenCalled();
    await mounted!.click(dialogButton('Cancel'));
    expect(api.deleteSchedule).not.toHaveBeenCalled();

    api.deleteSchedule.mockRejectedValueOnce(new WorkApiError('forbidden', 403, 'no'));
    await choose(1, 'work-schedule-delete');
    await mounted!.click(dialogButton('Delete'));
    await wait(() => expect(document.querySelector('[role="dialog"]')?.textContent).toContain('You may not change this schedule.'));
    expect(row(1)).not.toBeNull();

    await mounted!.click(dialogButton('Delete'));
    await wait(() => expect(row(1)).toBeNull());
    expect(api.deleteSchedule).toHaveBeenCalledWith(1);
    expect(row(2)).not.toBeNull();
  });
});

function fakeFile(id: number, scheduleId: number, size = 10) {
  return { id, schedule_id: scheduleId, name: `file-${id}.txt`, content_type: 'text/plain', size, sha256: 'x', added_at: AT };
}

describe('the files', () => {
  function shared(api: Partial<WorkApi>) {
    return { workspaceId: 'ws', api: api as WorkApi } as Parameters<typeof ScheduleFilesDialog>[0]['shared'];
  }

  async function pick(input: Element | null, files: File[]) {
    if (!input) throw new Error('no input');
    Object.defineProperty(input, 'files', { value: files, configurable: true });
    await act(async () => {
      input.dispatchEvent(new Event('change', { bubbles: true }));
    });
  }

  it('adds, refuses a file over 25 MB before a byte is sent, removes after a confirmation, and downloads', async () => {
    const schedule = fakeSchedule(1, { allowed: ADMIN_SCHEDULE, files: [fakeFile(5, 1)] });
    const { api } = fakeApi([schedule], ADMIN_PROJECT);
    const onChanged = vi.fn();
    const fetchFile = vi.fn(async () => new Response('bytes', { status: 200 }));
    URL.createObjectURL = vi.fn(() => 'blob:x');
    URL.revokeObjectURL = vi.fn();
    mounted = await mount(ScheduleFilesDialog, { shared: shared(api), schedule, onChanged, onClose: vi.fn(), fetchFile });

    await pick($('work-schedule-file-input'), [new File(['hello'], 'notes.txt', { type: 'text/plain' })]);
    await wait(() => expect(onChanged).toHaveBeenCalled());
    expect(api.addScheduleFile).toHaveBeenCalledWith(1, 'notes.txt', expect.any(File), 'text/plain');

    const big = new File(['x'], 'big.bin');
    Object.defineProperty(big, 'size', { value: 26 * 1024 * 1024 });
    await pick($('work-schedule-file-input'), [big]);
    expect($('work-schedule-files-problem')?.textContent).toContain('at most 25 MB');
    expect(api.addScheduleFile).toHaveBeenCalledTimes(1);

    await mounted.click($('work-schedule-file-remove'));
    await mounted.click(dialogButton('Remove'));
    await wait(() => expect(api.removeScheduleFile).toHaveBeenCalledWith(1, 5));

    await mounted.click(document.querySelector('.work-schedule-file-name'));
    await wait(() => expect(fetchFile).toHaveBeenCalledWith('/api/work/schedules/1/files/5'));
  });

  it('says why an upload is refused', async () => {
    const schedule = fakeSchedule(1, { allowed: ADMIN_SCHEDULE });
    const { api } = fakeApi([schedule], ADMIN_PROJECT);
    api.addScheduleFile.mockRejectedValueOnce(new WorkApiError('forbidden', 403, 'no'));
    mounted = await mount(ScheduleFilesDialog, { shared: shared(api), schedule, onChanged: vi.fn(), onClose: vi.fn() });
    await pick($('work-schedule-file-input'), [new File(['x'], 'a.txt')]);
    await wait(() => expect($('work-schedule-files-problem')?.textContent).toBe('1 file was not added to Schedule 1: a.txt. You may not change this schedule.'));
  });

  it('names the files that were not added in a message when the person left meanwhile', async () => {
    const schedule = fakeSchedule(1, { allowed: ADMIN_SCHEDULE });
    const { api } = fakeApi([schedule], ADMIN_PROJECT);
    const said = vi.spyOn(toast, 'error');
    let fail!: (error: unknown) => void;
    api.addScheduleFile.mockResolvedValueOnce({}).mockImplementationOnce(() => new Promise((_, reject) => (fail = reject)));
    mounted = await mount(ScheduleFilesDialog, { shared: shared(api), schedule, onChanged: vi.fn(), onClose: vi.fn() });
    await pick($('work-schedule-file-input'), [new File(['x'], 'a.txt'), new File(['y'], 'b.txt'), new File(['z'], 'c.txt')]);
    await wait(() => expect(api.addScheduleFile).toHaveBeenCalledTimes(2));
    await mounted.unmount();
    mounted = null;
    await act(async () => fail(new WorkApiError('unavailable', 503, 'No storage')));
    await vi.waitFor(() => expect(said).toHaveBeenCalledWith('2 files were not added to Schedule 1', 'b.txt, c.txt. No storage'));
  });
});

describe('the hand over', () => {
  const members = [
    { user_id: 'u1', principal_id: 'principal-ada', name: 'Ada', level: null },
    { user_id: 'u2', principal_id: 'principal-max', name: 'Max', level: 'member' },
    { user_id: 'u3', principal_id: 'principal-vera', name: 'Vera', level: 'viewer' },
    { user_id: 'u4', principal_id: null, name: 'Old' },
  ];

  it('offers the members by principal, not the viewers', () => {
    expect(candidatesOf(members)).toEqual([
      { principalId: 'principal-ada', userId: 'u1', label: 'Ada' },
      { principalId: 'principal-max', userId: 'u2', label: 'Max' },
    ]);
  });

  it.each(['principal-ada', 'u1'])('does not offer the person who has it, named by %s', async (ownerId) => {
    const schedule = fakeSchedule(1, { allowed: ADMIN_SCHEDULE, owner_id: ownerId });
    const { api } = fakeApi([schedule], ADMIN_PROJECT);
    const fetchMembers = vi.fn(async () => new Response(JSON.stringify(members), { status: 200 }));
    const shared = { workspaceId: 'ws', api: api as unknown as WorkApi } as Parameters<typeof HandOverDialog>[0]['shared'];
    mounted = await mount(HandOverDialog, { shared, schedule, onSaved: vi.fn(), onClose: vi.fn(), fetchMembers });
    await mounted.flush();
    expect(Array.from(($('work-schedule-owner') as HTMLSelectElement).options).map((o) => o.value)).toEqual(['', 'principal-max']);
  });

  it("hands over to a member, and shows a 422's reason on the field", async () => {
    const schedule = fakeSchedule(1, { allowed: ADMIN_SCHEDULE, owner_id: 'principal-ada' });
    const { api } = fakeApi([schedule], ADMIN_PROJECT);
    api.handOverSchedule
      .mockRejectedValueOnce(new WorkApiError('invalid', 422, 'principal-max does not work on project 1'))
      .mockResolvedValueOnce({ ...schedule, owner_id: 'principal-max', version: 2 });
    const onSaved = vi.fn();
    const fetchMembers = vi.fn(async () => new Response(JSON.stringify(members), { status: 200 }));
    const shared = { workspaceId: 'ws', api: api as unknown as WorkApi } as Parameters<typeof HandOverDialog>[0]['shared'];
    mounted = await mount(HandOverDialog, { shared, schedule, onSaved, onClose: vi.fn(), fetchMembers });
    await mounted.flush();
    expect(fetchMembers).toHaveBeenCalledWith('/api/workspaces/ws/members?roles=false', expect.anything());
    const select = $('work-schedule-owner') as HTMLSelectElement;
    // The owner is not offered again.
    expect(Array.from(select.options).map((o) => o.value)).toEqual(['', 'principal-max']);

    await mounted.select(select, 'principal-max');
    await mounted.click($('work-schedule-hand-over-save'));
    await wait(() => expect(fieldError('work-schedule-owner')).toBe('principal-max does not work on project 1'));
    expect(onSaved).not.toHaveBeenCalled();

    await mounted.click($('work-schedule-hand-over-save'));
    await wait(() => expect(onSaved).toHaveBeenCalled());
    expect(api.handOverSchedule).toHaveBeenLastCalledWith(1, 'principal-max');
  });
});
