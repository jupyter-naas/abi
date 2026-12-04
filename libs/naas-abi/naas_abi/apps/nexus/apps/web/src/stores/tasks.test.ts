// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FEATURE_LIST_TTL_MS } from '@/lib/feature-list-cache';
import { FAKE_API, fakeApi, freshFeatureCache, settle, signIn } from '@/lib/feature-list-cache.testkit';
import { DEFAULT_TASKS_SETTINGS, toIsoDate } from '@/lib/tasks';
import { authFetch } from './auth';
import { prefetchTasks, useTasksStore } from './tasks';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

const today = toIsoDate(new Date());
let titles: Record<string, string[]>;
let membersStatus = 200;
let api: { calls: string[] };
let clock: { advance: (ms: number) => void };

const task = (workspaceId: string, title: string) => ({ id: `${workspaceId}-${title}`, workspace_id: workspaceId, title });
const reads = (what: string) => api.calls.filter((call) => call.startsWith(`GET ${what}`));
const board = () => useTasksStore.getState().tasks.map((t) => t.title);

beforeEach(() => {
  titles = { 'ws-1': ['plan'], 'ws-2': ['ship'] };
  membersStatus = 200;
  api = fakeApi(({ method, path, url, body }) => {
    const ws = url.searchParams.get('workspace_id') ?? path.split('/')[3] ?? '';
    if (method === 'GET' && path === '/api/tasks/settings') return Response.json({ ...DEFAULT_TASKS_SETTINGS });
    if (method === 'GET' && path === '/api/tasks/iterations')
      return Response.json([{ id: `${ws}-it`, start_date: today, end_date: today, goal: '' }]);
    if (method === 'GET' && path.endsWith('/members')) return Response.json(membersStatus === 200 ? [] : { detail: 'no' }, { status: membersStatus });
    if (method === 'GET' && path === '/api/tasks') return Response.json((titles[ws] ?? []).map((t) => task(ws, t)));
    if (method === 'GET' && path === '/api/tasks/feed') return Response.json([]);
    if (method === 'POST' && path === '/api/tasks') {
      const title = (body as { title: string }).title;
      titles[ws] = [title, ...(titles[ws] ?? [])];
      return Response.json(task(ws, title));
    }
    return undefined;
  });
  clock = freshFeatureCache();
  useTasksStore.setState({ workspaceId: null, tasks: [], iterations: [], members: [], feed: [], loaded: false, error: null });
});

describe('the Tasks store on the resource cache', () => {
  it('shows a workspace held at once on a return, asking nothing', async () => {
    await useTasksStore.getState().load('ws-1');
    await useTasksStore.getState().load('ws-2');
    const back = useTasksStore.getState().load('ws-1');
    expect(useTasksStore.getState()).toMatchObject({ workspaceId: 'ws-1', loaded: true });
    expect(board()).toEqual(['plan']);
    await back;
    expect(reads('/api/tasks?')).toHaveLength(2);
    expect(reads('/api/tasks/settings')).toHaveLength(2);
  });

  it('shows the board held at once even when the members were refused', async () => {
    membersStatus = 403;
    await useTasksStore.getState().load('ws-1');
    await useTasksStore.getState().load('ws-2');
    void useTasksStore.getState().load('ws-1');
    expect(useTasksStore.getState()).toMatchObject({ workspaceId: 'ws-1', loaded: true, members: [] });
    expect(board()).toEqual(['plan']);
  });

  it('never shows the board of another workspace', async () => {
    await useTasksStore.getState().load('ws-1');
    const other = useTasksStore.getState().load('ws-2');
    expect(useTasksStore.getState()).toMatchObject({ tasks: [], loaded: false });
    await other;
    expect(board()).toEqual(['ship']);
  });

  it('refreshes what is old in the background, the board shown meanwhile', async () => {
    await useTasksStore.getState().load('ws-1');
    clock.advance(FEATURE_LIST_TTL_MS.tasks);
    titles['ws-1'] = ['plan', 'review'];
    const refresh = useTasksStore.getState().load('ws-1');
    expect(useTasksStore.getState().loaded).toBe(true);
    expect(board()).toEqual(['plan']);
    await refresh;
    expect(board()).toEqual(['plan', 'review']);
    // The settings and members are kept longer: not asked again.
    expect(reads('/api/tasks/settings')).toHaveLength(1);
    expect(reads('/api/tasks?')).toHaveLength(2);
  });

  it('after a change, reads again only what it dropped', async () => {
    await useTasksStore.getState().load('ws-1');
    await useTasksStore.getState().createTask({ title: 'write' });
    await settle();
    expect(board()).toEqual(['write', 'plan']);
    // The feed after the change: read once.
    expect(reads('/api/tasks/feed')).toHaveLength(2);
    await useTasksStore.getState().load('ws-1');
    expect(reads('/api/tasks?')).toHaveLength(2);
    expect(reads('/api/tasks/settings')).toHaveLength(1);
    expect(reads('/api/tasks/feed')).toHaveLength(2);
    expect(board()).toEqual(['write', 'plan']);
  });

  it("reads everything again when the agent changed tasks (force)", async () => {
    await useTasksStore.getState().load('ws-1');
    await useTasksStore.getState().load('ws-1', { force: true });
    expect(reads('/api/tasks?')).toHaveLength(2);
    expect(reads('/api/tasks/settings')).toHaveLength(2);
  });

  it('drops the settings after they are saved elsewhere', async () => {
    await useTasksStore.getState().load('ws-1');
    await authFetch(`${FAKE_API}/api/tasks/settings?workspace_id=ws-1`, { method: 'PUT', body: '{}' });
    await useTasksStore.getState().load('ws-1');
    expect(reads('/api/tasks/settings')).toHaveLength(2);
    expect(reads('/api/tasks/iterations')).toHaveLength(2);
    expect(reads('/api/tasks?')).toHaveLength(1);
  });

  it('forgets everything on a session change', async () => {
    await useTasksStore.getState().load('ws-1');
    signIn('two');
    await settle();
    expect(useTasksStore.getState()).toMatchObject({ workspaceId: null, tasks: [], loaded: false });
    await useTasksStore.getState().load('ws-1');
    expect(reads('/api/tasks?')).toHaveLength(2);
  });

  it('is warmed by a rail prefetch', async () => {
    prefetchTasks('ws-1');
    await settle();
    await useTasksStore.getState().load('ws-1');
    expect(reads('/api/tasks?')).toHaveLength(1);
    expect(reads('/api/tasks/feed')).toHaveLength(1);
    expect(board()).toEqual(['plan']);
  });
});
