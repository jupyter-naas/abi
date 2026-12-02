import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { DatasetInfo } from '@/components/datasets/datasets-types';

const net = vi.hoisted(() => ({
  calls: [] as string[],
  rows: {} as Record<string, Record<string, number>>,
  failRows: new Set<string>(),
}));

const table = (namespace: string, name: string): DatasetInfo => ({
  namespace,
  name,
  columns: [],
  partitions: [],
  primary_key: [],
  snapshot_id: 1,
  location: '',
  rows: null,
});
const TABLES = [table('finance', 'invoices'), table('finance', 'budgets'), table('hr', 'employees')];

vi.mock('@/stores/auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/stores/auth')>()),
  authFetch: vi.fn(async (url: string) => {
    net.calls.push(url);
    const parsed = new URL(url, 'http://x');
    if (parsed.pathname === '/api/datasets/rows') {
      const namespace = parsed.searchParams.get('namespace') ?? '';
      if (net.failRows.has(namespace)) return new Response('{}', { status: 500 });
      return new Response(JSON.stringify({ namespace, rows: net.rows[namespace] ?? {} }), { status: 200 });
    }
    return new Response(JSON.stringify({ datasets: TABLES, total: TABLES.length }), { status: 200 });
  }),
}));

import { useDatasetsStore, withRowCounts } from './datasets';

const lists = () => net.calls.filter((url) => url.startsWith('/api/datasets/?'));
const counts = () => net.calls.filter((url) => url.startsWith('/api/datasets/rows?'));

describe('the datasets store', () => {
  beforeEach(() => {
    net.calls = [];
    net.rows = { finance: { invoices: 3, budgets: 2 }, hr: { employees: 7 } };
    net.failRows = new Set();
    useDatasetsStore.setState({ datasets: [], workspaceId: null, loading: false, countingRows: false, error: null });
  });

  it('lists once for callers asking at once (the page and the sidebar)', async () => {
    const { fetchDatasets } = useDatasetsStore.getState();
    await Promise.all([fetchDatasets('ws-1'), fetchDatasets('ws-1')]);
    expect(lists()).toHaveLength(1);
  });

  it('fills the rows in per namespace after the list, then stops counting', async () => {
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    const state = useDatasetsStore.getState();
    expect(state.datasets.map((t) => [t.name, t.rows])).toEqual([
      ['invoices', 3],
      ['budgets', 2],
      ['employees', 7],
    ]);
    expect(counts().map((url) => new URL(url, 'http://x').searchParams.get('namespace')).sort()).toEqual(['finance', 'hr']);
    expect(state.countingRows).toBe(false);
    expect(state.loading).toBe(false);
  });

  it('leaves a namespace whose count fails without rows', async () => {
    net.failRows.add('hr');
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    const rows = Object.fromEntries(useDatasetsStore.getState().datasets.map((t) => [t.name, t.rows]));
    expect(rows).toEqual({ invoices: 3, budgets: 2, employees: null });
  });

  it('lists again on a refresh once the list is in', async () => {
    const { fetchDatasets } = useDatasetsStore.getState();
    await fetchDatasets('ws-1');
    await fetchDatasets('ws-1');
    expect(lists()).toHaveLength(2);
  });
});

describe('withRowCounts', () => {
  it('sets the rows of the namespace\'s counted tables only', () => {
    const out = withRowCounts(TABLES, 'finance', { invoices: 5 });
    expect(out.map((t) => t.rows)).toEqual([5, null, null]);
  });
});
