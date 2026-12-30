// @vitest-environment jsdom
/** The Work board: what the bar offers and applies, and where a link brings the person. */
import { act, createElement, useSyncExternalStore, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { MEDIA } from '@/lib/breakpoints';
import type { BoardState } from '@/components/work/use-board';
import type { WorkspaceWork } from '@/components/work/workspace-work';
import type { Run, Task, TaskState } from '@/lib/work/types';
import { FAKE_DEFINITION, fakeAgent, fakeProject, fakeRun, fakeTask, fakeWorkflow } from '@/lib/work/work.testkit';

const page = vi.hoisted(() => ({ search: '', phone: false, listeners: new Set<() => void>(), board: null as unknown, shared: null as unknown }));

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('next/link', () => ({ default: ({ children, ...props }: Record<string, unknown> & { children?: ReactNode }) => createElement('a', props, children) }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => '/workspace/ws/work',
  useParams: () => ({ workspaceId: 'ws' }),
  useSearchParams: () =>
    new URLSearchParams(
      useSyncExternalStore(
        (listener) => (page.listeners.add(listener), () => page.listeners.delete(listener)),
        () => page.search,
        () => page.search,
      ),
    ),
}));
vi.mock('@/lib/router-navigation', () => ({
  replaceQuery: (_router: unknown, href: string) => {
    page.search = href.split('?')[1] ?? '';
    for (const listener of page.listeners) listener();
  },
}));
vi.mock('@/hooks/use-is-mobile', () => ({ useIsMobile: () => page.phone, isMobileViewport: () => page.phone }));
vi.mock('@/components/shell/header', () => ({ Header: () => null }));
vi.mock('@/components/work/task-panel/board-side-panel', () => ({ BoardSidePanel: () => null }));
vi.mock('@/components/work/use-board', () => ({ useBoard: () => page.board }));
vi.mock('@/components/work/workspace-work', () => ({ useWorkspaceWork: () => page.shared }));

import WorkBoardRoute from './work';

/** Review has two agents, and both work. */
const WORKFLOW = fakeWorkflow();
const SHORT = fakeWorkflow({
  id: 2,
  name: 'Short',
  default: false,
  definition: { columns: FAKE_DEFINITION.columns.filter((column) => column.id !== 'qa').map((column) => ({ ...column, agents: column.agents.length > 0 ? [fakeAgent(column.id)] : [] })), edges: [] },
});

function show(tasks: Task[], runs: Record<number, Run[]> = {}) {
  const states = new Map<number, TaskState>(
    Object.entries(runs).map(([id, list]) => [Number(id), { task_id: Number(id), held: null, after: [], after_hold: null, runs: list }]),
  );
  page.board = {
    tasks: new Map(tasks.map((task) => [task.id, task])),
    allowed: { 1: ['GetTask', 'MoveTask'], 2: ['GetTask', 'MoveTask'] },
    states,
    waiting: new Set(),
    you: null,
    loading: false,
    error: null,
    reload: vi.fn(),
    apply: vi.fn(),
  } satisfies BoardState;
}

let mounted: Mounted | null = null;
beforeEach(() => {
  localStorage.clear();
  page.search = '';
  page.phone = false;
  page.shared = {
    workspaceId: 'ws',
    api: {},
    projects: [fakeProject(1, { name: 'Ads', workflow_id: 2, allowed: ['CreateTask'] }), fakeProject(2, { name: 'Shop', workflow_id: 1, allowed: ['CreateTask'] })],
    workflows: [WORKFLOW, SHORT],
    projectsError: null,
    workflowsError: null,
  } as unknown as WorkspaceWork;
  // jsdom gives no element a size: the list has a screen of 400 px.
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(400);
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

const open = async (search = '') => {
  page.search = search;
  mounted = await mount(WorkBoardRoute, {});
  await mounted.flush();
};
const named = (name: string) => [...document.querySelectorAll('button')].find((button) => (button.getAttribute('aria-label') ?? button.textContent?.trim()) === name) ?? null;
const keep = (view: Record<string, unknown>) =>
  localStorage.setItem(
    'nexus.work.views.ws',
    JSON.stringify({ activeViewId: 'v', views: [{ id: 'v', name: 'Kept', type: 'columns', visible: [], filters: [], sort: null, groupBy: 'stage', ...view }] }),
  );
const cards = () => [...document.querySelectorAll('[data-task-id]')].map((card) => Number(card.getAttribute('data-task-id')));

describe('the groups of the board', () => {
  const two = [fakeTask(1, { stage: 'review', project_id: 2 })];
  const both = { 1: [fakeRun('a', { task_id: 1, agent: 'review', column: 'review', status: 'running' }), fakeRun('b', { task_id: 1, agent: 'helper', column: 'review', status: 'running' })] };

  it('never have a task two times: the agents are no group', async () => {
    show(two, both);
    await open();
    await mounted!.click(named('Group'));
    const items = [...document.querySelectorAll('button')].map((button) => button.textContent?.trim());
    expect(items).toContain('Project');
    expect(items).not.toContain('Agent');
  });

  it('a view kept with that group shows the stages', async () => {
    keep({ groupBy: 'agent' });
    show(two, both);
    await open();
    expect(cards()).toEqual([1]);
    expect(document.querySelector('[data-column]')).not.toBeNull();
    await mounted!.click(named('Group'));
    const marked = [...document.querySelectorAll('button.bg-muted')].map((button) => button.textContent?.trim());
    expect(marked).toEqual(['Stage']);
  });
});

describe('the board on a phone', () => {
  const tasks = [
    fakeTask(1, { title: 'Cedar', stage: 'incoming', project_id: 2, updated_at: '2026-12-03T00:00:00Z' }),
    fakeTask(2, { title: 'Ash', stage: 'incoming', project_id: 2, updated_at: '2026-12-02T00:00:00Z' }),
    fakeTask(3, { title: 'Birch', stage: 'incoming', project_id: 2, updated_at: '2026-12-01T00:00:00Z' }),
  ];

  it('has the newest change first, and the order of the bar when the person chose one', async () => {
    page.phone = true;
    show(tasks);
    await open('view=columns');
    expect(cards()).toEqual([1, 2, 3]);
    await mounted!.unmount();
    keep({ sort: { property: 'title', direction: 'asc' } });
    await open('view=columns');
    expect(cards()).toEqual([2, 3, 1]);
  });

  it('offers no Group on the Board, whose groups are the states; the List has it', async () => {
    page.phone = true;
    show(tasks);
    await open('view=columns');
    expect(named('Sort')).not.toBeNull();
    expect(named('Group')).toBeNull();
    await mounted!.unmount();
    await open('view=list');
    expect(named('Group')).not.toBeNull();
  });
});

describe('a link to a task of the List', () => {
  it('brings its row in sight, and leaves the list to the person after that', async () => {
    show(Array.from({ length: 300 }, (_, index) => fakeTask(index + 1, { stage: 'incoming', project_id: 2 })));
    await open('view=list&task=250');
    const list = document.querySelector('[data-testid="work-list"]')!;
    expect(cards()).toContain(250);
    expect(list.scrollTop).toBeGreaterThan(0);
    await act(async () => {
      list.scrollTop = 0;
      list.dispatchEvent(new Event('scroll', { bubbles: true }));
    });
    await mounted!.flush();
    expect(cards()).toContain(1);
    expect(cards()).not.toContain(250);
  });
});

describe('a task open in a group that is folded', () => {
  it('does not take the list with it when the person opens the group', async () => {
    show(Array.from({ length: 300 }, (_, index) => fakeTask(index + 1, { stage: 'incoming', project_id: 2 })));
    await open('view=list');
    const group = () => document.querySelector('.work-list-group-name');
    await mounted!.click(group());
    act(() => {
      page.search = 'view=list&task=250';
      for (const listener of page.listeners) listener();
    });
    await mounted!.click(group());
    await mounted!.flush();
    expect(document.querySelector('[data-testid="work-list"]')!.scrollTop).toBe(0);
    expect(cards()).toContain(1);
  });
});

describe('"New task" of a column', () => {
  it('starts in that column, in a project that has it', async () => {
    show([fakeTask(1, { stage: 'qa', project_id: 2 })]);
    await open();
    await mounted!.click(named('New task in QA'));
    const [project, stage] = [...document.querySelectorAll<HTMLSelectElement>('[data-testid="work-new-task-dialog"] select')];
    expect(project.selectedOptions[0].textContent).toBe('Shop');
    expect(stage.value).toBe('qa');
  });

  it('is not offered on the board of a project that the person may not add to, though another has the stage', async () => {
    const shared = page.shared as { projects: { id: number; allowed: string[] }[] };
    // Both projects have the same workflow.
    shared.projects = shared.projects.map((project) => ({ ...project, workflow_id: 1, allowed: project.id === 2 ? [] : ['CreateTask'] }));
    show([fakeTask(1, { stage: 'review', project_id: 2 })]);
    await open('project=2');
    expect(cards()).toEqual([1]);
    expect(named('New task in Review')).toBeNull();
  });

  it('is not offered when no project of the person has the stage', async () => {
    const shared = page.shared as { projects: { id: number; allowed: string[] }[] };
    shared.projects = shared.projects.map((project) => (project.id === 2 ? { ...project, allowed: [] } : project));
    show([fakeTask(1, { stage: 'qa', project_id: 2 })]);
    await open();
    expect(named('New task in QA')).toBeNull();
    expect(named('New task in Review')).not.toBeNull();
  });
});
