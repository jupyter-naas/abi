// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createWorkspaceDatasetsApi } from '@/components/datasets/datasets-api';
import { FEATURE_LIST_TTL_MS } from '@/lib/feature-list-cache';
import { fakeApi, freshFeatureCache, settle, signIn } from '@/lib/feature-list-cache.testkit';
import { prefetchDatasets, useDatasetsStore } from './datasets';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

const table = (namespace: string, name: string) => ({
  namespace,
  name,
  columns: [],
  partitions: [],
  primary_key: [],
  snapshot_id: 1,
  location: '',
  rows: null,
});
let tables: Record<string, ReturnType<typeof table>[]>;
let api: { calls: string[] };
let clock: { advance: (ms: number) => void };

const lists = () => api.calls.filter((call) => call.startsWith('GET /api/datasets/?'));
const counts = () => api.calls.filter((call) => call.startsWith('GET /api/datasets/rows?'));
const shown = () => useDatasetsStore.getState().datasets.map((t) => `${t.namespace}.${t.name}:${t.rows}`);

beforeEach(() => {
  tables = {
    'ws-1': [table('finance', 'invoices'), table('hr', 'employees')],
    'ws-2': [table('ops', 'tickets')],
  };
  api = fakeApi(({ method, path, url }) => {
    const ws = url.searchParams.get('workspace_id') ?? '';
    if (method === 'GET' && path === '/api/datasets/') return Response.json({ datasets: tables[ws] ?? [] });
    if (method === 'GET' && path === '/api/datasets/rows') {
      const namespace = url.searchParams.get('namespace') ?? '';
      const rows = Object.fromEntries((tables[ws] ?? []).filter((t) => t.namespace === namespace).map((t) => [t.name, 5]));
      return Response.json({ namespace, rows });
    }
    if (path.endsWith('/query')) return Response.json({ columns: [], rows: [] });
    if (method === 'POST' || method === 'DELETE') return Response.json(table('finance', 'new'));
    return undefined;
  });
  clock = freshFeatureCache();
  useDatasetsStore.setState({ datasets: [], workspaceId: null, loading: false, refreshing: false, loaded: false, error: null });
});

describe('the datasets list on the resource cache', () => {
  it('shows tables and counts held at once on a return, without asking again', async () => {
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    await useDatasetsStore.getState().fetchDatasets('ws-2');
    const back = useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(useDatasetsStore.getState()).toMatchObject({ workspaceId: 'ws-1', loading: false });
    expect(shown()).toEqual(['finance.invoices:5', 'hr.employees:5']);
    await back;
    expect(lists()).toHaveLength(2);
    expect(counts()).toHaveLength(3);
  });

  it('never shows the tables of another workspace', async () => {
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    const other = useDatasetsStore.getState().fetchDatasets('ws-2');
    expect(useDatasetsStore.getState()).toMatchObject({ datasets: [], loading: true });
    await other;
    expect(shown()).toEqual(['ops.tickets:5']);
  });

  it('refreshes old tables in the background, the held ones shown meanwhile', async () => {
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    clock.advance(FEATURE_LIST_TTL_MS.datasets);
    tables['ws-1'] = [...tables['ws-1'], table('hr', 'payroll')];
    const refresh = useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(useDatasetsStore.getState().loading).toBe(false);
    expect(shown()).toEqual(['finance.invoices:5', 'hr.employees:5']);
    await refresh;
    expect(shown()).toEqual(['finance.invoices:5', 'hr.employees:5', 'hr.payroll:5']);
    expect(lists()).toHaveLength(2);
  });

  it('reads again after a create, an upload and a drop, never after a query', async () => {
    const write = createWorkspaceDatasetsApi('ws-1');
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    await write.query('finance', 'select 1');
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(lists()).toHaveLength(1);

    await write.create('finance', 'new', 'a\n1');
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(lists()).toHaveLength(2);
    await write.upload('finance', 'new', 'a\n2', 'append');
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(lists()).toHaveLength(3);
    await write.drop('finance', 'new');
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(lists()).toHaveLength(4);
  });

  it('reads again on Refresh (force)', async () => {
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    await useDatasetsStore.getState().fetchDatasets('ws-1', { force: true });
    expect(lists()).toHaveLength(2);
    expect(counts()).toHaveLength(4);
  });

  it('forgets everything on a session change', async () => {
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    signIn('two');
    await settle();
    expect(useDatasetsStore.getState()).toMatchObject({ datasets: [], workspaceId: null, loaded: false });
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(lists()).toHaveLength(2);
  });

  it('is warmed by a rail prefetch', async () => {
    prefetchDatasets('ws-1');
    await settle();
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(lists()).toHaveLength(1);
  });

  it('keeps a namespace label when the held list is shown again', async () => {
    api = fakeApi(({ method, path, url }) => {
      const ws = url.searchParams.get('workspace_id') ?? '';
      if (method === 'GET' && path === '/api/datasets/') {
        return Response.json({
          datasets: tables[ws] ?? [],
          namespaces: [{ namespace: 'finance', label: 'Finance', description: 'Ledgers.' }],
        });
      }
      if (method === 'GET' && path === '/api/datasets/rows') {
        const namespace = url.searchParams.get('namespace') ?? '';
        const rows = Object.fromEntries((tables[ws] ?? []).filter((t) => t.namespace === namespace).map((t) => [t.name, 5]));
        return Response.json({ namespace, rows });
      }
      return undefined;
    });
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(useDatasetsStore.getState().datasets.find((t) => t.namespace === 'finance')?.namespace_label).toBe('Finance');
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(lists()).toHaveLength(1);
    expect(useDatasetsStore.getState().datasets.find((t) => t.namespace === 'finance')?.namespace_label).toBe('Finance');
    expect(useDatasetsStore.getState().datasets.find((t) => t.namespace === 'hr')?.namespace_label).toBeUndefined();
  });
});
