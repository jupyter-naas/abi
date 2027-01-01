// @vitest-environment jsdom
import { act, createElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { WorkspaceWorkProvider } from '@/components/work/workspace-work';
import { currentToasts, dismissToast } from '@/components/ui/toast';
import { mount, type Mounted } from '@/lib/testing/mount';
import { WorkApiError, type WorkApi } from '@/lib/work/api';
import type { Project, ProjectChanges, RepositoryList } from '@/lib/work/types';
import { fakeProject, fakeWorkflow } from '@/lib/work/work.testkit';
import { registerTestCatalog } from '@/i18n/testing';
import WorkProjectRoute from './project';

registerTestCatalog();

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({
  useParams: () => ({ workspaceId: 'ws', projectId: '1' }),
  useRouter: () => router,
  usePathname: () => '/workspace/ws/work/projects/1',
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/components/shell/header', () => ({ Header: () => null }));
vi.mock('@/lib/work/changes', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/work/changes')>()),
  followChanges: ({ signal }: { signal: AbortSignal }) =>
    new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve())),
}));

const option = (id: string, extra = {}) => ({
  id,
  forge: '',
  forge_label: 'git.example.com',
  default_branch: 'main',
  url: `https://git.example.com/${id}`,
  empty: false,
  in_workspace: true,
  ...extra,
});
const REPOSITORIES: RepositoryList = {
  available: true,
  items: [
    option('acme/web'),
    option('github:acme/app', { forge: 'github', forge_label: 'github', url: 'https://github.com/acme/app' }),
    option('acme/bare', { empty: true }),
    option('acme/shared', { in_workspace: false }),
  ],
  unanswered: [],
};
const PROJECT = fakeProject(1, {
  name: 'Web',
  workflow_id: 1,
  repository: 'acme/web',
  default_branch: 'release',
  pull_requests: true,
  protected: true,
  instructions: 'Run the tests.',
  use_workspace: true,
  setup: 'make install',
  allowed: ['GetProject', 'UpdateProject'],
});

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  router.replace.mockClear();
  currentToasts().forEach((toast) => dismissToast(toast.id));
});

function server(project: Project = PROJECT, extra: Partial<WorkApi> = {}) {
  const held = { project };
  const api = {
    projects: vi.fn(async () => ({ items: [held.project], allowed: [] })),
    workflows: vi.fn(async () => ({ items: [fakeWorkflow()], allowed: [] })),
    project: vi.fn(async () => held.project),
    updateProject: vi.fn(async (_id: number, changes: ProjectChanges) => {
      const { default_branch, repository, ...rest } = changes;
      held.project = {
        ...held.project,
        ...rest,
        ...(default_branch !== undefined && { default_branch: default_branch || null }),
        ...(repository !== undefined && { repository: repository || null }),
        version: held.project.version + 1,
      };
      return held.project;
    }),
    repositories: vi.fn(async () => REPOSITORIES),
    repositoryBranches: vi.fn(async (_ws: string, repository: string) => ({
      repository,
      default_branch: 'main',
      items: [
        { name: 'main', default: true },
        { name: 'release', default: false },
      ],
    })),
    board: vi.fn(async () => ({ tasks: [], allowed: { '1': ['LandTask'] } })),
    deleteProject: vi.fn(async () => {}),
    ...extra,
  };
  return { api: api as unknown as WorkApi & typeof api, held };
}

async function open(api: WorkApi) {
  const Tree = () => createElement(WorkspaceWorkProvider, { workspaceId: 'ws', enabled: true, api }, createElement(WorkProjectRoute));
  mounted = await mount(Tree, {});
  const page = mounted;
  const at = <T extends HTMLElement>(id: string) => page.host.querySelector<T>(`[data-testid="${id}"]`);
  await page.waitFor(() => {
    expect(at('work-project-ready')).not.toBeNull();
    expect(page.host.querySelector('[data-ready-state="loading"]')).toBeNull();
  });
  const ready = () => [...page.host.querySelectorAll('[data-ready]')].map((el) => el.getAttribute('data-ready-state'));
  return { page, at, ready, text: () => page.host.textContent ?? '' };
}

describe('a project’s settings', () => {
  it('sends only what changed, then shows the stored project and checks again', async () => {
    const { api } = server();
    const { page, at, ready } = await open(api);
    expect(ready()).toEqual(['met', 'met', 'met', 'met', 'met']);
    expect(at<HTMLButtonElement>('work-project-save')!.disabled).toBe(true);
    expect(at<HTMLButtonElement>('work-project-discard')!.disabled).toBe(true);

    const reads = api.board.mock.calls.length;
    await page.select(at('work-project-branch'), '');
    await page.click(at('work-project-save'));
    await page.waitFor(() => expect(at<HTMLButtonElement>('work-project-save')!.disabled).toBe(true));
    expect(api.updateProject).toHaveBeenCalledExactlyOnceWith(1, { default_branch: '' });
    await page.waitFor(() => expect(api.board.mock.calls.length).toBeGreaterThan(reads));
    expect(at<HTMLSelectElement>('work-project-branch')!.value).toBe('');
  });

  it('lists the repositories with their forge, the workspace’s first, and starts another one on its default branch', async () => {
    const { api } = server();
    const { page, at } = await open(api);
    const select = at<HTMLSelectElement>('work-project-repository')!;
    expect([...select.querySelectorAll('optgroup')].map((g) => g.label)).toEqual(['In this workspace', 'Others you can read']);
    expect([...select.options].map((o) => o.textContent)).toEqual([
      'None: nothing of this project lands',
      'acme/web · git.example.com',
      'acme/app · github',
      'acme/bare · git.example.com (it has no branch yet)',
      'acme/shared · git.example.com',
    ]);
    expect(select.options[3].disabled).toBe(true);
    await page.select(select, 'github:acme/app');
    await page.waitFor(() => expect(api.repositoryBranches).toHaveBeenCalledWith('ws', 'github:acme/app', expect.anything()));
    await page.click(at('work-project-pull-requests'));
    await page.click(at('work-project-save'));
    expect(api.updateProject).toHaveBeenCalledExactlyOnceWith(1, {
      repository: 'github:acme/app',
      default_branch: '',
      pull_requests: false,
    });
  });

  it('discards the edits', async () => {
    const { api } = server();
    const { page, at } = await open(api);
    await page.type(at('work-project-name'), 'Site');
    expect(at<HTMLButtonElement>('work-project-save')!.disabled).toBe(false);
    await page.click(at('work-project-discard'));
    expect(at<HTMLInputElement>('work-project-name')!.value).toBe('Web');
    await page.type(at('work-project-name'), '  ');
    expect(at<HTMLButtonElement>('work-project-save')!.disabled).toBe(true);
  });

  it('shows a refusal at the repository, and keeps the edits', async () => {
    const refusal = new WorkApiError('invalid', 422, 'github:acme/app is not placed in this workspace.', { code: 'INVALID' });
    const { api } = server(PROJECT, { updateProject: vi.fn(async () => Promise.reject(refusal)) } as Partial<WorkApi>);
    const { page, at } = await open(api);
    await page.select(at('work-project-repository'), 'github:acme/app');
    await page.click(at('work-project-save'));
    await page.waitFor(() => expect(at('work-project-repository')!.getAttribute('aria-invalid')).toBe('true'));
    expect(page.host.querySelector('[role="alert"]')?.textContent).toMatch(/not placed in this workspace/);
    expect(at<HTMLSelectElement>('work-project-repository')!.value).toBe('github:acme/app');
  });

  it('reads the project again after a conflict, says so, and keeps the edits', async () => {
    const conflict = new WorkApiError('conflict', 409, 'x', { version: 2 });
    const { api, held } = server(PROJECT, { updateProject: vi.fn(async () => Promise.reject(conflict)) } as Partial<WorkApi>);
    const { page, at, text } = await open(api);
    held.project = { ...PROJECT, pull_requests: false, version: 2 };
    await page.type(at('work-project-name'), 'Site');
    await page.click(at('work-project-save'));
    await page.waitFor(() => expect(at<HTMLInputElement>('work-project-pull-requests')!.checked).toBe(false));
    expect(text()).toMatch(/Someone changed this project first/);
    expect(at<HTMLInputElement>('work-project-name')!.value).toBe('Site');
  });

  it('shows a refusal that names no field on the page, when more than one was sent', async () => {
    const refusal = new WorkApiError('invalid', 422, 'A project named taken already exists in this workspace.', { code: 'INVALID' });
    const { api } = server(PROJECT, { updateProject: vi.fn(async () => Promise.reject(refusal)) } as Partial<WorkApi>);
    const { page, at, text } = await open(api);
    await page.type(at('work-project-name'), 'taken');
    await page.select(at('work-project-repository'), 'github:acme/app');
    await page.click(at('work-project-save'));
    await page.waitFor(() => expect(text()).toContain('A project named taken already exists'));
    expect(page.host.querySelector('[aria-invalid="true"]')).toBeNull();
  });

  it('shows a refused protection that comes after the save, with no click', async () => {
    const { api, held } = server();
    const { page, at, ready, text } = await open(api);
    api.updateProject.mockImplementation(async () => {
      held.project = { ...held.project, default_branch: null, protected: false, version: 2 };
      return held.project;
    });
    await page.select(at('work-project-branch'), '');
    await page.click(at('work-project-save'));
    await page.waitFor(() => expect(ready()).toEqual(['met', 'met', 'met', 'met', 'waits']));
    expect(text()).toContain('Work protects main on the forge now.');
    // The project itself does not change: its version stays.
    held.project = { ...held.project, unprotected: 'main in acme/web is not protected on the forge.' };
    await page.waitFor(() => expect(ready()[4]).toBe('missing'));
    expect(text()).toContain('main in acme/web is not protected on the forge.');
  });

  it('shows the stored project to a person who loses the right during an edit', async () => {
    const refusal = new WorkApiError('forbidden', 403, 'You may not change this project.');
    const { api, held } = server(PROJECT, { updateProject: vi.fn(async () => Promise.reject(refusal)) } as Partial<WorkApi>);
    const { page, at, text } = await open(api);
    await page.select(at('work-project-repository'), 'github:acme/app');
    held.project = { ...PROJECT, allowed: ['GetProject'] };
    await page.click(at('work-project-save'));
    await page.waitFor(() => expect(at('work-project-save')).toBeNull());
    expect(page.host.querySelector('.work-project-form')!.textContent).toContain('acme/web · git.example.com');
    expect(text()).not.toContain('acme/app');
    const leave = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(leave);
    expect(leave.defaultPrevented).toBe(false);
  });

  it('is text for a person who may not change it, with every field and their own right to land', async () => {
    const { api } = server({ ...PROJECT, allowed: ['GetProject'] }, {
      board: vi.fn(async () => ({ tasks: [], allowed: { '1': ['GetTask'] } })),
    } as unknown as Partial<WorkApi>);
    const { page, at, ready, text } = await open(api);
    expect(at('work-project-save')).toBeNull();
    expect(at('work-project-discard')).toBeNull();
    expect(page.host.querySelectorAll('input, select, textarea')).toHaveLength(0);
    for (const said of [
      'Only an admin of this workspace changes these settings.',
      'Web',
      'Standard (the default)',
      'acme/web · git.example.com',
      'release',
      'On: a task gets a pull request before it lands.',
      'Run the tests.',
      'Workspace instructionsAdded',
      'Organization instructionsNot added',
      'make install',
      'The agent runs this command first, in each run that has a repository.',
    ]) {
      expect(text()).toContain(said);
    }
    expect(text()).not.toMatch(/put no secret|20,000|4,000|Delete the project/);
    expect(page.host.querySelector('a[href="https://git.example.com/acme/web"]')).not.toBeNull();
    expect(ready()).toEqual(['met', 'met', 'met', 'missing', 'met']);
  });

  it('takes the branch by hand when the branches can’t be listed, and says that it can’t check', async () => {
    const down = new WorkApiError('unavailable', 503, 'No answer', { retryAfter: 1 });
    const { api } = server(PROJECT, { repositoryBranches: vi.fn(async () => Promise.reject(down)) } as Partial<WorkApi>);
    const { page, at, ready } = await open(api);
    expect(at('work-project-branch')!.tagName).toBe('INPUT');
    expect(ready()).toEqual(['met', 'met', 'unknown', 'met', 'unknown']);
    api.repositoryBranches.mockImplementation(async (_ws: string, repository: string) => ({
      repository,
      default_branch: 'main',
      items: [{ name: 'release', default: false }],
    }));
    await page.click(at('work-project-check-again'));
    await page.waitFor(() => expect(ready()).toEqual(['met', 'met', 'met', 'met', 'met']));
  });

  it('says that a project is not here', async () => {
    const { api } = server(PROJECT, {
      project: vi.fn(async () => Promise.reject(new WorkApiError('not_found', 404, 'Not found'))),
    } as Partial<WorkApi>);
    const Tree = () => createElement(WorkspaceWorkProvider, { workspaceId: 'ws', enabled: true, api }, createElement(WorkProjectRoute));
    mounted = await mount(Tree, {});
    await mounted.waitFor(() => expect(mounted!.host.textContent).toContain('This project is not here'));
  });
});

describe('the texts of a project’s agents', () => {
  const field = (at: (id: string) => Element | null, id: string) => at(id) as HTMLTextAreaElement;

  it('sends only the text that changed, and keeps the lines of a stored command', async () => {
    const { api } = server({ ...PROJECT, setup: 'uv sync\nmake install' });
    const { page, at, text } = await open(api);
    expect(field(at, 'work-project-setup').value).toBe('uv sync\nmake install');
    expect(field(at, 'work-project-setup').dir).toBe('ltr');
    expect(text()).toContain('The agent runs this command first, in each run that has a repository.');
    expect(text()).toContain('put no secret in them');
    expect(at('work-project-instructions-count')!.textContent).toBe('14 / 20,000');

    await page.type(at('work-project-instructions'), 'Run the tests 🙂');
    expect(at('work-project-instructions-count')!.textContent).toBe('15 / 20,000');
    await page.click(at('work-project-save'));
    expect(api.updateProject).toHaveBeenCalledExactlyOnceWith(1, { instructions: 'Run the tests 🙂' });
    await page.waitFor(() => expect(at<HTMLButtonElement>('work-project-save')!.disabled).toBe(true));
    expect(field(at, 'work-project-instructions').value).toBe('Run the tests 🙂');
  });

  it('clears both', async () => {
    const { api } = server();
    const { page, at } = await open(api);
    await page.type(at('work-project-instructions'), '');
    await page.type(at('work-project-setup'), '');
    await page.click(at('work-project-save'));
    expect(api.updateProject).toHaveBeenCalledExactlyOnceWith(1, { instructions: '', setup: '' });
  });

  it('says the limit at the field and does not save, by the button or by Enter, and cuts nothing', async () => {
    const { api } = server();
    const { page, at, text } = await open(api);
    const long = 'x'.repeat(4_001);
    await page.type(at('work-project-setup'), long);
    const setup = field(at, 'work-project-setup');
    expect(setup.value).toBe(long);
    expect(setup.getAttribute('aria-invalid')).toBe('true');
    expect(setup.hasAttribute('maxlength')).toBe(false);
    expect(page.host.querySelector('[role="alert"]')!.textContent).toBe('The limit is 4,000 characters.');
    expect(text()).toContain('4,001 / 4,000');
    expect(at<HTMLButtonElement>('work-project-save')!.disabled).toBe(true);
    await act(async () => {
      page.host.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(api.updateProject).not.toHaveBeenCalled();
    await page.type(at('work-project-setup'), 'x'.repeat(4_000));
    expect(at<HTMLButtonElement>('work-project-save')!.disabled).toBe(false);
  });

  it('shows the server’s refusal at the text it is about', async () => {
    const refusal = new WorkApiError('invalid', 422, 'Instructions are limited to 20000 characters.', { code: 'INVALID' });
    const { api } = server(PROJECT, { updateProject: vi.fn(async () => Promise.reject(refusal)) } as Partial<WorkApi>);
    const { page, at } = await open(api);
    await page.type(at('work-project-instructions'), 'New.');
    await page.click(at('work-project-save'));
    await page.waitFor(() => expect(at('work-project-instructions')!.getAttribute('aria-invalid')).toBe('true'));
    expect(page.host.querySelector('[role="alert"]')!.textContent).toBe('Instructions are limited to 20000 characters.');
    expect(field(at, 'work-project-instructions').value).toBe('New.');
  });
});

describe('the delete of a project', () => {
  const DELETABLE = { ...PROJECT, allowed: ['GetProject', 'UpdateProject', 'DeleteProject'] };
  const dialog = () => document.querySelector('[role="dialog"]');
  const button = (name: string) =>
    [...dialog()!.querySelectorAll('button')].find((b) => b.textContent?.trim() === name) as HTMLButtonElement;
  const refusing = (kind: 'invalid' | 'unavailable' | 'conflict' | 'forbidden' | 'not_found', status: number, said: string) =>
    ({ deleteProject: vi.fn(async () => Promise.reject(new WorkApiError(kind, status, said))) }) as unknown as Partial<WorkApi>;

  it('is for who may delete it, also without the right to change it', async () => {
    const { api } = server();
    const first = await open(api);
    expect(first.at('work-project-delete')).toBeNull();
    await first.page.unmount();
    const { page, at, text } = await open(server({ ...PROJECT, allowed: ['GetProject', 'DeleteProject'] }).api);
    expect(at('work-project-delete')).not.toBeNull();
    expect(at('work-project-save')).toBeNull();
    expect(page.host.querySelectorAll('textarea')).toHaveLength(0);
    expect(text()).toContain('Only a project with no task and no schedule can be deleted.');
  });

  it('asks first, then opens the projects in place of the page, with the project out of the list', async () => {
    const deleteProject = vi.fn(async () => {});
    const { api, held } = server(DELETABLE, { deleteProject } as unknown as Partial<WorkApi>);
    const { page, at } = await open(api);
    await page.click(at('work-project-delete'));
    expect(dialog()!.textContent).toContain('Delete the project Web?');
    await page.click(button('Cancel'));
    expect(dialog()).toBeNull();
    expect(deleteProject).not.toHaveBeenCalled();

    const lists = api.projects.mock.calls.length;
    await page.click(at('work-project-delete'));
    await page.click(button('Delete'));
    await page.waitFor(() => expect(router.replace).toHaveBeenCalledExactlyOnceWith('/workspace/ws/work/projects'));
    expect(deleteProject).toHaveBeenCalledExactlyOnceWith(held.project.id);
    expect(api.projects.mock.calls.length).toBeGreaterThan(lists);
    expect(currentToasts().map((toast) => [toast.tone, toast.title, toast.detail])).toEqual([['success', 'Project deleted', 'Web']]);
  });

  it('keeps the dialog open on a project in use, with the server’s words and where to look', async () => {
    const { api } = server(DELETABLE, refusing('invalid', 422, 'Project 1 has tasks: delete them first, archived ones included.'));
    const { page, at } = await open(api);
    await page.click(at('work-project-delete'));
    await page.click(button('Delete'));
    await page.waitFor(() => expect(dialog()!.textContent).toContain('Project 1 has tasks: delete them first'));
    expect([...dialog()!.querySelectorAll('a')].map((a) => a.getAttribute('href'))).toEqual([
      '/workspace/ws/work?view=list&project=1',
      '/workspace/ws/work?view=list&project=1&archived=1',
      '/workspace/ws/work/schedules',
    ]);
    expect(router.replace).not.toHaveBeenCalled();
    expect(currentToasts()).toEqual([]);
  });

  it.each([
    ['unavailable', 503, 'The sandboxes of the deleted tasks of project 1 are still being removed: try again in a minute.'],
    ['conflict', 409, 'Project 1 changed.'],
    ['forbidden', 403, 'You do not have permission to do this'],
  ] as const)('says a %s in the dialog, and can be tried again', async (kind, status, said) => {
    const { api } = server(DELETABLE, refusing(kind, status, said));
    const { page, at } = await open(api);
    await page.click(at('work-project-delete'));
    await page.click(button('Delete'));
    await page.waitFor(() => expect(dialog()!.textContent).toContain(said));
    expect(dialog()!.querySelectorAll('a')).toHaveLength(0);
    expect(button('Delete').disabled).toBe(false);
    api.deleteProject.mockImplementation(async () => {});
    await page.click(button('Delete'));
    await page.waitFor(() => expect(router.replace).toHaveBeenCalledOnce());
  });

  it('takes a project that is gone already for deleted, and says so', async () => {
    const { api } = server(DELETABLE, refusing('not_found', 404, 'Not found'));
    const { page, at } = await open(api);
    await page.click(at('work-project-delete'));
    await page.click(button('Delete'));
    await page.waitFor(() => expect(router.replace).toHaveBeenCalledExactlyOnceWith('/workspace/ws/work/projects'));
    expect(currentToasts().map((toast) => toast.title)).toEqual(['This project is gone.']);
  });

  it('does not show the page of a project that is not here while its delete has no answer', async () => {
    let answer = () => {};
    const deleteProject = vi.fn(() => new Promise<void>((resolve) => (answer = resolve)));
    const { api } = server(DELETABLE, { deleteProject } as unknown as Partial<WorkApi>);
    const { page, at, text } = await open(api);
    await page.click(at('work-project-delete'));
    await page.click(button('Delete'));
    // The live stream says the delete before its own answer comes: the project is read again.
    api.project.mockImplementation(async () => Promise.reject(new WorkApiError('not_found', 404, 'Not found')));
    const reads = api.project.mock.calls.length;
    await page.click(at('work-project-check-again'));
    await page.waitFor(() => expect(api.project.mock.calls.length).toBeGreaterThan(reads));
    await page.flush();
    expect(text()).not.toContain('This project is not here');
    await act(async () => answer());
    await page.waitFor(() => expect(router.replace).toHaveBeenCalledOnce());
  });

  it('leaves a person who went to another page where they are', async () => {
    let answer = () => {};
    const deleteProject = vi.fn(() => new Promise<void>((resolve) => (answer = resolve)));
    const { api } = server(DELETABLE, { deleteProject } as unknown as Partial<WorkApi>);
    const { page, at } = await open(api);
    await page.click(at('work-project-delete'));
    await page.click(button('Delete'));
    await page.unmount();
    mounted = null;
    await act(async () => answer());
    expect(router.replace).not.toHaveBeenCalled();
    expect(currentToasts().map((toast) => toast.title)).toEqual(['Project deleted']);
  });
});
