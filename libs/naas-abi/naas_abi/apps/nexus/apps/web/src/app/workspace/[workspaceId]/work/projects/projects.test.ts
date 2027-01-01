// @vitest-environment jsdom
import { act, createElement, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const push = vi.hoisted(() => vi.fn());
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('next/link', () => ({
  default: ({ children, href, ...props }: Record<string, unknown> & { children?: ReactNode; href?: unknown }) =>
    createElement('a', { ...props, href: String(href) }, children),
}));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push, replace: vi.fn() }),
  usePathname: () => '/workspace/ws/work/projects',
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

import { registerTestCatalog } from '@/i18n/testing';
import { toast } from '@/components/ui/toast';
import { WorkShortcutsProvider } from '@/components/work/work-shortcuts';
import { WorkspaceWorkProvider } from '@/components/work/workspace-work';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import { fakeTask, fakeWorkflow } from '@/lib/work/work.testkit';
import type { Project, Task } from '@/lib/work/types';
import WorkProjectsRoute from './projects';

registerTestCatalog();

const ADMIN = ['GetProject', 'UpdateProject'];
const STANDARD = fakeWorkflow();
const OTHER = { ...fakeWorkflow(), id: 2, name: 'Research', default: false };

function project(id: number, extra: Partial<Project> = {}): Project {
  return {
    id,
    workspace_id: 'ws',
    name: `Project ${id}`,
    instructions: '',
    setup: '',
    use_workspace: false,
    use_organisation: false,
    workflow_id: null,
    pull_requests: false,
    issues: false,
    default_branch: null,
    repository: null,
    version: 1,
    allowed: ADMIN,
    ...extra,
  };
}

function fakeApi(projects: Project[], tasks: Task[] = [], listAllowed: string[] = ['CreateProject']) {
  const state = { projects, tasks, held: [] as number[] };
  const keep = (saved: Project) => {
    state.projects = [...state.projects.filter((p) => p.id !== saved.id), saved];
    return saved;
  };
  return {
    state,
    api: {
      projects: vi.fn(async () => ({ items: state.projects, allowed: listAllowed })),
      workflows: vi.fn(async () => ({ items: [STANDARD, OTHER], allowed: [] })),
      board: vi.fn(async (_ws: string, params: { taskIds?: number[] } = {}) => ({
        tasks: params.taskIds ? state.tasks.filter((task) => params.taskIds!.includes(task.id)) : state.tasks,
        states: state.held.map((id) => ({ task_id: id, held: 'The checks failed.', runs: [], after: [] })),
        allowed: { '1': ['MoveTask', 'StartRun', 'ApproveStage', 'LandTask'] },
      })),
      repositories: vi.fn(async () => ({
        items: [{ id: 'acme/web', forge_label: '', in_workspace: true, empty: false }],
        available: true,
        unanswered: [],
      })),
      createProject: vi.fn(async (_ws: string, input: { name: string; repository?: string }) =>
        keep(project(9, { name: input.name, repository: input.repository ?? null, workflow_id: STANDARD.id })),
      ),
      updateProject: vi.fn(async (id: number, change: Partial<Project>) =>
        keep({ ...state.projects.find((p) => p.id === id)!, ...change, version: 2 }),
      ),
    },
  };
}

let mounted: Mounted | null = null;
const $ = (testId: string, root: ParentNode = document) => root.querySelector<HTMLElement>(`[data-testid="${testId}"]`);
const row = (id: number) => document.querySelector<HTMLElement>(`[data-project-id="${id}"]`)!;
const cell = (id: number, name: string) => $(`work-project-${name}`, row(id))!;
const wait = (assertion: () => void) => mounted!.waitFor(assertion);

async function render(api: unknown, settled = true) {
  const Tree = () =>
    createElement(
      WorkShortcutsProvider,
      null,
      createElement(WorkspaceWorkProvider, { workspaceId: 'ws', enabled: true, api: api as WorkApi }, createElement(WorkProjectsRoute)),
    );
  mounted = await mount(Tree, {});
  await act(async () => live.onSync?.('connect'));
  if (settled) await wait(() => expect($('work-project-open')?.textContent).toMatch(/^\d+$/));
}

async function openMenu(id: number, name: string) {
  const button = $(name, row(id))!;
  await act(async () => button.focus());
  await act(async () => {
    button.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }));
  });
}
const key = (name: string) =>
  act(async () => {
    (document.activeElement ?? document.body).dispatchEvent(new KeyboardEvent('keydown', { key: name, bubbles: true, cancelable: true }));
  });

beforeEach(() => {
  live.onChange = null;
  live.onSync = null;
  push.mockClear();
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

describe('the table', () => {
  it("says each project's workflow, numbers, repository and last change, and links the numbers to the board", async () => {
    const { api } = fakeApi(
      [project(1, { repository: 'acme/web' }), project(2, { workflow_id: 2 })],
      [fakeTask(1, { stage: 'incoming' }), fakeTask(2, { stage: 'done' })],
    );
    await render(api);
    expect(cell(1, 'open').textContent).toBe('1');
    expect(cell(1, 'open').querySelector('a')?.getAttribute('href')).toBe('/workspace/ws/work?project=1&done=0');
    expect(cell(1, 'narrow').textContent).toBe(`${STANDARD.name} · 1 open task`);
    expect(cell(1, 'repository').textContent).toBe('acme/web');
    expect(cell(1, 'changed').querySelector('time')).not.toBeNull();
    expect($('work-project-workflow', row(1))?.textContent).toBe(STANDARD.name);

    expect($('work-project-workflow', row(2))?.textContent).toBe('Research');
    expect(cell(2, 'open').textContent).toBe('0');
    expect(cell(2, 'needs').textContent).toBe('None');
    // Only a known zero goes from a phone's row.
    expect(cell(2, 'needs').hasAttribute('data-none')).toBe(true);
    expect(cell(2, 'repository').textContent).toBe('Not connected');
    expect(cell(2, 'changed').textContent).toBe('No task yet');
  });

  it('counts what needs the reader, live, with a link to those tasks', async () => {
    const { api, state } = fakeApi([project(1)], [fakeTask(1, { stage: 'incoming' })]);
    await render(api);
    expect(cell(1, 'needs').textContent).toBe('None');
    state.held = [1];
    await act(async () => live.onChange!({ workspace: 'ws', project: 1, documents: [{ collection: 'task_cards', id: '1', version: 5 }] }));
    await wait(() => expect(cell(1, 'needs').textContent).toBe('1'));
    expect(cell(1, 'needs').querySelector('a')?.getAttribute('href')).toBe('/workspace/ws/work?project=1&needs=1');
    expect(cell(1, 'needs').querySelector('[data-state-sign]')?.getAttribute('data-state-sign')).toBe('need');
  });

  it('says that the branch is not protected, and only then', async () => {
    const { api } = fakeApi([project(1, { repository: 'acme/web', unprotected: 'main in acme/web is not protected: HTTP 403' }), project(2)]);
    await render(api);
    expect(cell(1, 'repository').textContent).toBe('acme/webBranch not protected');
    expect(cell(1, 'repository').querySelector('[data-state-sign]')?.getAttribute('data-state-sign')).toBe('need');
    expect(row(2).textContent).not.toContain('not protected');
  });

  it('opens the settings from the row and the name, and the board or the settings from the menu', async () => {
    await render(fakeApi([project(1), project(2)]).api);
    expect($('work-project-settings', row(1))?.getAttribute('href')).toBe('/workspace/ws/work/projects/1');
    await mounted!.click(cell(1, 'changed'));
    expect(push).toHaveBeenLastCalledWith('/workspace/ws/work/projects/1');
    push.mockClear();
    await openMenu(1, 'work-project-menu');
    // An item is in the page's React tree, but it is not a press of the row.
    await mounted!.click($('work-project-menu-board'));
    expect(push.mock.calls).toEqual([['/workspace/ws/work?project=1']]);
  });

  it('moves with j and k, and n opens "New project"', async () => {
    await render(fakeApi([project(1), project(2)]).api);
    await key('j');
    await key('j');
    expect(document.activeElement).toBe($('work-project-settings', row(2)));
    await key('k');
    expect(document.activeElement).toBe($('work-project-settings', row(1)));
    await key('n');
    expect($('work-project-dialog')).not.toBeNull();
  });
});

describe('what is not known', () => {
  it('shows no zero and no "None" while the tasks are read', async () => {
    const { api } = fakeApi([project(1)]);
    api.board.mockImplementation(() => new Promise(() => undefined));
    await render(api, false);
    await wait(() => expect(row(1)).not.toBeNull());
    for (const name of ['open', 'needs', 'changed']) expect(cell(1, name).textContent).toBe('');
    // On a phone too: a bar in the line under the name, and the cell of "needs you" is there.
    expect(cell(1, 'narrow').textContent).toBe(`${STANDARD.name} · `);
    expect(cell(1, 'narrow').querySelector('.animate-pulse')).not.toBeNull();
    expect(cell(1, 'needs').hasAttribute('data-none')).toBe(false);
    expect(document.querySelector('[role="alert"]')).toBeNull();
  });

  it('shows a dash and the reason after a failed read, and the numbers after "Try again"', async () => {
    const { api } = fakeApi([project(1)], [fakeTask(1, { stage: 'incoming' })]);
    const read = api.board.getMockImplementation()!;
    api.board.mockImplementation(async () => {
      throw new WorkApiError('unavailable', 503, 'The board does not answer.');
    });
    await render(api, false);
    await wait(() => expect(document.querySelector('[role="alert"]')?.textContent).toContain('The board does not answer.'));
    for (const name of ['open', 'needs', 'changed']) expect(cell(1, name).textContent).toMatch(/^—Not known/);
    expect(cell(1, 'narrow').textContent).toMatch(new RegExp(`^${STANDARD.name} · —Not known`));
    expect(cell(1, 'needs').hasAttribute('data-none')).toBe(false);
    api.board.mockImplementation(read);
    await mounted!.click(document.querySelector('[data-action="retry"]'));
    await wait(() => expect(cell(1, 'open').textContent).toBe('1'));
    expect(document.querySelector('[role="alert"]')).toBeNull();

    // A later read that fails keeps the last numbers.
    api.board.mockImplementation(async () => {
      throw new WorkApiError('unavailable', 503, 'The board does not answer.');
    });
    await act(async () => live.onSync!('reset'));
    await wait(() => expect(document.querySelector('[role="alert"]')).not.toBeNull());
    expect(cell(1, 'open').textContent).toBe('1');
  });
});

describe('the workflow in the row', () => {
  it('changes it, and says so', async () => {
    const { api } = fakeApi([project(1)]);
    await render(api);
    await openMenu(1, 'work-project-workflow');
    await mounted!.click($('work-project-workflow-2'));
    expect(api.updateProject).toHaveBeenCalledWith(1, { workflow_id: 2 });
    await wait(() => expect($('work-project-workflow', row(1))?.textContent).toBe('Research'));
    expect(push).not.toHaveBeenCalled();
  });

  it('is text for who may not change the project; no "New project" for who may not make one', async () => {
    const { api } = fakeApi([project(1, { allowed: ['GetProject'] })], [], []);
    await render(api);
    expect($('work-project-workflow', row(1))).toBeNull();
    expect($('work-project-workflow-text', row(1))?.textContent).toBe(STANDARD.name);
    expect($('work-new-project')).toBeNull();
  });
});

describe('New project', () => {
  const dialog = () => $('work-project-dialog')!;
  const make = () => [...dialog().querySelectorAll('button')].find((b) => b.textContent?.startsWith('Make'))!;

  async function open(change?: (api: ReturnType<typeof fakeApi>['api']) => void) {
    const fake = fakeApi([project(1)]);
    change?.(fake.api);
    await render(fake.api);
    await mounted!.click($('work-new-project'));
    await mounted!.flush();
    await mounted!.type(dialog().querySelector('input'), 'Site');
    return fake.api;
  }

  it('sends the repository with the project, and the workflow after it', async () => {
    const api = await open();
    await mounted!.select($('work-project-repository', dialog()), 'acme/web');
    await mounted!.select($('work-project-dialog-workflow'), '2');
    await mounted!.click(make());
    await wait(() => expect($('work-project-dialog')).toBeNull());
    expect(api.createProject).toHaveBeenCalledWith('ws', { name: 'Site', repository: 'acme/web' });
    expect(api.updateProject).toHaveBeenCalledWith(9, { workflow_id: 2 });
  });

  it('with the default workflow and no repository, sends the name only, and says what is missing', async () => {
    const api = await open();
    expect(dialog().textContent).toContain('the work cannot land');
    await mounted!.click(make());
    await wait(() => expect(row(9)).not.toBeNull());
    expect(api.createProject).toHaveBeenCalledWith('ws', { name: 'Site' });
    expect(api.updateProject).not.toHaveBeenCalled();
  });

  it('a workflow that is refused leaves the project, and is said', async () => {
    const said = vi.spyOn(toast, 'error');
    await open((api) => api.updateProject.mockRejectedValue(new WorkApiError('forbidden', 403, 'x')));
    await mounted!.select($('work-project-dialog-workflow'), '2');
    await mounted!.click(make());
    await wait(() => expect(row(9)).not.toBeNull());
    expect($('work-project-dialog')).toBeNull();
    expect(said).toHaveBeenCalledWith(expect.stringContaining('workflow'), 'You may not change this project.');
  });

  it('shows a refused repository on its field, and makes a project when the repositories cannot be read', async () => {
    const api = await open((fake) => fake.repositories.mockRejectedValue(new WorkApiError('unavailable', 503, 'x')));
    expect(dialog().querySelector('[data-action="retry"]')).not.toBeNull();
    api.createProject.mockRejectedValueOnce(new WorkApiError('invalid', 422, 'Another project has it', { field: 'repository' }));
    await mounted!.click(make());
    await wait(() => expect($('work-project-repository', dialog())?.getAttribute('aria-invalid')).toBe('true'));
    expect(dialog().textContent).toContain('Another project has it');
    await mounted!.click(make());
    await wait(() => expect(row(9)).not.toBeNull());
  });
});
