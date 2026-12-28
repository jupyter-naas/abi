// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { useDatasetsStore } from '@/stores/datasets';
import { useWorkspaceStore } from '@/stores/workspace';
import { createPlatformDatasetsApi, createWorkspaceDatasetsApi, parsePartitions, tableFromEntry } from './datasets-api';
import { DatasetsDashboard, type DatasetsDashboardProps } from './datasets-dashboard';
import { datasetsTotals, filterDatasets, namespaceAbout, namespaceIdUnderLabel } from './datasets-model';
import {
  filterParts as filterPartsIn,
  formatMo as formatMoIn,
  namespaceDescription as namespaceDescriptionIn,
  namespaceSubtitle as namespaceSubtitleIn,
  tableChips as tableChipsIn,
  tableSubtitle as tableSubtitleIn,
} from './datasets-format';
import { testDatasetsFormat } from './datasets-format.testkit';
import { testTranslator } from '@/i18n/testing';
import type { DatasetInfo } from './datasets-types';
import type { DataApi } from '@/app/settings/system/data/data-api';

const table = (namespace: string, name: string, extra: Partial<DatasetInfo> & { cols?: string[] } = {}): DatasetInfo => {
  const { cols = [], ...rest } = extra;
  return {
    namespace,
    name,
    columns: cols.map((column) => ({ name: column, type: 'string' })),
    partitions: [],
    primary_key: [],
    snapshot_id: 1,
    location: '',
    ...rest,
  };
};

// The figures and card lines as an English page writes them.
const EN = testDatasetsFormat('en');
const formatMo = (bytes: number | null | undefined) => formatMoIn(EN, bytes);
const namespaceSubtitle = (tables: DatasetInfo[]) => namespaceSubtitleIn(EN, tables);
const namespaceDescription = (tables: DatasetInfo[]) => namespaceDescriptionIn(EN, tables);
const tableSubtitle = (t: DatasetInfo) => tableSubtitleIn(EN, t);
const tableChips = (names: string[], max?: number) => tableChipsIn(EN, names, max);
const filterParts = (filters: Parameters<typeof filterPartsIn>[1]) => filterPartsIn(EN, filters);

const TABLES = [
  table('finance', 'invoices', { cols: ['amount', 'customer'], rows: 1200 }),
  table('finance', 'budgets', { rows: null }),
  table('hr', 'employees', { cols: ['salary'], rows: 30 }),
  table('sales', 'orders', { cols: ['customer'], rows: 5 }),
];

describe('filterDatasets', () => {
  it('keeps the namespaces picked, every one when none is', () => {
    expect(filterDatasets(TABLES, [], '')).toHaveLength(4);
    expect(filterDatasets(TABLES, ['finance', 'hr'], '').map((t) => t.name)).toEqual(['invoices', 'budgets', 'employees']);
  });

  it('searches a table by its name, its namespace or a column, every word', () => {
    expect(filterDatasets(TABLES, [], 'customer').map((t) => t.name)).toEqual(['invoices', 'orders']);
    expect(filterDatasets(TABLES, [], 'HR').map((t) => t.name)).toEqual(['employees']);
    expect(filterDatasets(TABLES, ['sales'], 'customer orders').map((t) => t.name)).toEqual(['orders']);
    const labelled = TABLES.map((table) => (table.namespace === 'finance' ? { ...table, namespace_label: 'Finance' } : table));
    expect(filterDatasets(labelled, [], 'Finance').map((t) => t.name)).toEqual(['invoices', 'budgets']);
    expect(filterDatasets(labelled, [], 'finance').map((t) => t.name)).toEqual(['invoices', 'budgets']);
  });
});

describe('datasetsTotals', () => {
  it('counts the namespaces, tables and known rows of the tables given', () => {
    const totals = datasetsTotals(filterDatasets(TABLES, ['hr', 'sales'], ''));
    expect(totals).toMatchObject({ namespaces: 2, tables: 2, rows: 35, rowsPartial: false, sizeBytes: null });
  });

  it('sums the known rows and says so when some table has none', () => {
    const totals = datasetsTotals(filterDatasets(TABLES, ['finance'], ''));
    expect(totals.rows).toBe(1200);
    expect(totals.rowsPartial).toBe(true);
  });

  it('is unknown, not zero, when no table has a count', () => {
    const totals = datasetsTotals([table('a', 'x'), table('a', 'y', { rows: null })]);
    expect(totals.rows).toBeNull();
    expect(totals.rowsPartial).toBe(false);
    expect(datasetsTotals([])).toMatchObject({ namespaces: 0, tables: 0, rows: null });
  });

  it('adds the sizes the tables have', () => {
    const totals = datasetsTotals([table('a', 'x', { size_bytes: 1_000_000 }), table('a', 'y', { size_bytes: 500_000 })]);
    expect(formatMo(totals.sizeBytes)).toBe('1.5 MB');
  });
});

describe('formatMo', () => {
  it('writes bytes as decimal megabytes with one decimal', () => {
    expect(formatMo(184_200_000)).toBe('184.2 MB');
    expect(formatMo(184_249_999)).toBe('184.2 MB');
    expect(formatMo(0)).toBe('0.0 MB');
    expect(formatMo(1_234_500_000)).toBe('1,234.5 MB');
    // French writes its own decimal comma and unit.
    expect(formatMoIn(testDatasetsFormat('fr'), 184_200_000)).toBe('184,2\u202fMo');
  });

  it('shows an unknown size as a dash', () => {
    expect(formatMo(null)).toBe('—');
    expect(formatMo(undefined)).toBe('—');
    expect(formatMo(Number.NaN)).toBe('—');
  });
});

describe('card lines', () => {
  it('says how many tables, rows and columns', () => {
    expect(namespaceSubtitle(filterDatasets(TABLES, ['finance'], ''))).toBe('2 tables · 1,200 rows');
    expect(namespaceSubtitle([table('a', 'x')])).toBe('1 table');
    expect(tableSubtitle(TABLES[0])).toBe('1,200 rows · 2 cols');
    expect(tableSubtitle(TABLES[1])).toBe('0 cols');
  });

  it('shows the first table names and how many more', () => {
    expect(tableChips(['a', 'b', 'c'], 2)).toEqual({ names: ['a', 'b'], more: '+1 more' });
    expect(tableChips(['a'], 2)).toEqual({ names: ['a'], more: null });
  });

  it('names the active filters', () => {
    expect(filterParts({ namespaces: [], query: ' ' })).toEqual([]);
    expect(filterParts({ namespaces: ['hr'], query: '' })).toEqual(['hr']);
    expect(filterParts({ namespaces: ['hr', 'sales'], query: 'invoice' })).toEqual(['2 namespaces', "'invoice'"]);
  });
});

describe('the datasets store filters', () => {
  beforeEach(() => {
    useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1' });
    useDatasetsStore.setState({ workspaceId: 'ws-1', datasets: TABLES, namespaceFilter: [], searchQuery: '' });
  });

  it('picks namespaces and searches, and Clear resets both', () => {
    const store = useDatasetsStore.getState();
    store.toggleNamespaceFilter('hr');
    store.toggleNamespaceFilter('sales');
    store.toggleNamespaceFilter('hr');
    store.setSearchQuery('invoice');
    expect(useDatasetsStore.getState()).toMatchObject({ namespaceFilter: ['sales'], searchQuery: 'invoice' });
    useDatasetsStore.getState().clearFilters();
    expect(useDatasetsStore.getState()).toMatchObject({ namespaceFilter: [], searchQuery: '' });
  });

  it('starts another workspace with no filter and none of the last one\'s tables', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ datasets: [] }), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    useDatasetsStore.setState({ namespaceFilter: ['hr'], searchQuery: 'pay' });
    await useDatasetsStore.getState().fetchDatasets('ws-1');
    expect(useDatasetsStore.getState()).toMatchObject({ namespaceFilter: ['hr'], searchQuery: 'pay' });
    await useDatasetsStore.getState().fetchDatasets('ws-2');
    expect(useDatasetsStore.getState()).toMatchObject({ workspaceId: 'ws-2', namespaceFilter: [], searchQuery: '', datasets: [] });
    vi.unstubAllGlobals();
  });

  it('keeps only the folded namespaces across reloads', () => {
    const persisted = useDatasetsStore.persist.getOptions().partialize?.(useDatasetsStore.getState());
    expect(Object.keys(persisted ?? {})).toEqual(['collapsedNamespaces']);
  });
});

describe('the datasets APIs', () => {
  it('reads a workspace\'s tables with its id', async () => {
    const fetcher = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify({ datasets: TABLES }), { status: 200 }));
    const api = createWorkspaceDatasetsApi('ws 1', fetcher);
    expect(await api.list()).toHaveLength(4);
    expect(fetcher.mock.calls[0][0]).toBe('/api/datasets/?workspace_id=ws+1');
    await api.preview('hr', 'employees', { limit: 10, snapshotId: 3 });
    expect(fetcher.mock.calls[1][0]).toBe('/api/datasets/hr/employees/preview?workspace_id=ws+1&limit=10&snapshot_id=3');
  });

  it('puts what the deployment says of a namespace on its tables', async () => {
    const body = {
      datasets: [table('crm', 'accounts'), table('crm', 'deals'), table('ops', 'runs')],
      namespaces: [{ namespace: 'crm', label: 'CRM', description: 'Accounts, nightly.' }],
    };
    const fetcher = vi.fn(async () => new Response(JSON.stringify(body), { status: 200 }));
    const listed = await createWorkspaceDatasetsApi('ws-1', fetcher).list();
    expect(namespaceAbout(listed.filter((t) => t.namespace === 'crm'))).toEqual({
      label: 'CRM',
      description: 'Accounts, nightly.',
    });
    const ops = listed.filter((t) => t.namespace === 'ops');
    expect(namespaceAbout(ops)).toEqual({ label: null, description: null });
    // No description said: the namespace's tables and rows describe it.
    expect(namespaceDescription(ops)).toBe(namespaceSubtitle(ops));
    expect(namespaceIdUnderLabel('crm', listed.filter((t) => t.namespace === 'crm'))).toBe('crm');
    expect(namespaceIdUnderLabel('ops', ops)).toBeNull();
  });

  it('reads a namespace\'s row counts from /rows', async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ namespace: 'hr', rows: { employees: 7 } }), { status: 200 }));
    const api = createWorkspaceDatasetsApi('ws-1', fetcher);
    expect(await api.rows!('hr')).toEqual({ employees: 7 });
    expect((fetcher.mock.calls[0] as unknown[])[0]).toBe('/api/datasets/rows?workspace_id=ws-1&namespace=hr');
  });

  it('turns a failure into an error with its reason', async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify({ detail: 'Nope' }), { status: 403 }));
    await expect(createWorkspaceDatasetsApi('ws-1', fetcher).list()).rejects.toMatchObject({ message: 'Nope', status: 403 });
  });

  it('lists every namespace\'s tables on the platform, from the browser\'s entries', async () => {
    const entry = (id: string, attributes: Record<string, string> = {}) => ({
      id,
      name: id.split('/').pop() ?? id,
      kind: id.includes('/') ? ('item' as const) : ('container' as const),
      actions: [],
      size: null,
      modified: null,
      attributes,
    });
    const list = vi.fn(async (_service: string, parent: string) => ({
      ok: true as const,
      data: {
        parent,
        listable: true,
        next_cursor: null,
        entries:
          parent === ''
            ? [entry('github')]
            : [entry('github/commits', { columns: '10', summary: 'sha, day, +8 more', rows: '42', primary_key: 'sha', partitions: 'day (month), repo' })],
      },
    }));
    const api = createPlatformDatasetsApi({ list } as unknown as DataApi);
    const [commits] = await api.list();
    expect(commits).toMatchObject({ namespace: 'github', name: 'commits', rows: 42, primary_key: ['sha'] });
    expect(commits.columns).toHaveLength(10);
    expect(commits.columns.slice(0, 2).map((c) => c.name)).toEqual(['sha', 'day']);
    expect(commits.partitions).toEqual([
      { column: 'day', transform: 'month' },
      { column: 'repo', transform: 'identity' },
    ]);
    await expect(api.query('github', 'SELECT 1')).rejects.toMatchObject({ text: { key: 'datasets.api.sqlInWorkspace' } });
    expect(testTranslator('en')('datasets.api.sqlInWorkspace')).toMatch(/workspace/);
  });

  it('leaves a table with no count without rows', () => {
    const entry = { id: 'a/b', name: 'b', kind: 'item' as const, actions: [], size: null, modified: null, attributes: {} };
    expect(tableFromEntry('a', entry).rows).toBeNull();
    expect(parsePartitions(undefined)).toEqual([]);
  });
});

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

function props(overrides: Partial<DatasetsDashboardProps> = {}): DatasetsDashboardProps {
  return {
    scope: 'workspace',
    tables: TABLES,
    onOpenNamespace: vi.fn(),
    onOpenTable: vi.fn(),
    ...overrides,
  };
}

/** The count badge next to the page's title. */
const titleBadge = (host: HTMLElement) => host.querySelector('h2')?.nextElementSibling?.textContent ?? null;

describe('DatasetsDashboard', () => {
  it('counts what it shows next to the title, a card per namespace over the filtered tables, and clears the filters', async () => {
    const onClearFilters = vi.fn();
    const onOpenNamespace = vi.fn();
    mounted = await mount(DatasetsDashboard, props({ filters: { namespaces: ['finance', 'hr'], query: '' }, onClearFilters, onOpenNamespace }));

    expect(titleBadge(mounted.host)).toBe('2 namespaces · 3 tables');
    expect(mounted.host.querySelector('.datasets-kpis')).toBeNull();
    const cards = [...mounted.host.querySelectorAll('[data-namespace]')];
    expect(cards.map((c) => c.getAttribute('data-namespace'))).toEqual(['finance', 'hr']);
    expect(cards[0].textContent).toContain('2 tables · 1,200 rows');
    expect([...cards[0].querySelectorAll('.datasets-chip')].map((c) => c.textContent)).toEqual(['invoices', 'budgets']);
    expect(mounted.host.querySelector('.datasets-filtered')?.textContent).toBe('Filtered:2 namespaces·Clear');

    await mounted.click(cards[1]);
    expect(onOpenNamespace).toHaveBeenCalledWith('hr');
    await mounted.click(mounted.host.querySelector('.datasets-filtered button'));
    expect(onClearFilters).toHaveBeenCalled();
  });

  it('shows a namespace\'s tables, still searched, with their key and partition', async () => {
    const onOpenTable = vi.fn();
    const tables = [
      ...TABLES,
      table('finance', 'ledger', { cols: ['id'], rows: 3, primary_key: ['id'], partitions: [{ column: 'day', transform: 'month' }] }),
    ];
    mounted = await mount(DatasetsDashboard, props({ tables, namespace: 'finance', filters: { namespaces: ['hr'], query: 'id' }, onClearFilters: vi.fn(), onOpenTable }));

    expect(titleBadge(mounted.host)).toBe('1 table');
    expect(mounted.host.querySelector('[data-action="back"]')).toBeNull();
    const card = mounted.host.querySelector('[data-table="finance.ledger"]')!;
    expect(card.textContent).toContain('3 rows · 1 col');
    expect(card.querySelector('[title="Primary key"]')?.textContent).toBe('id');
    expect(card.querySelector('[title="Partitioned by"]')?.textContent).toBe('day (month)');
    // Inside a namespace the picker does not apply: only the search shows as a filter.
    expect(mounted.host.querySelector('.datasets-filtered')?.textContent).toBe("Filtered:'id'·Clear");
    await mounted.click(card);
    expect(onOpenTable).toHaveBeenCalledWith(tables[4]);
  });

  it('titles a namespace by its label and describes it as the deployment does', async () => {
    const about = { namespace_label: 'Finance', namespace_description: 'Ledgers, closed monthly.' };
    const tables = TABLES.map((t) => (t.namespace === 'finance' ? { ...t, ...about } : t));
    mounted = await mount(DatasetsDashboard, props({ tables, namespace: 'finance' }));
    expect(mounted.host.querySelector('h2')?.textContent).toBe('Finance');
    expect(mounted.host.textContent).toContain('Ledgers, closed monthly.');
  });

  it('shows a labelled namespace card with its identifier under the label', async () => {
    const tables = TABLES.map((t) => (t.namespace === 'finance' ? { ...t, namespace_label: 'Finance' } : t));
    mounted = await mount(DatasetsDashboard, props({ tables, workspaceId: null }));
    const finance = mounted.host.querySelector('[data-namespace="finance"]')!;
    expect(finance.querySelector('.data-card-title')?.textContent).toBe('Finance');
    expect(finance.querySelector('.data-card-id')?.textContent).toBe('finance');
    const hr = mounted.host.querySelector('[data-namespace="hr"]')!;
    expect(hr.querySelector('.data-card-title')?.textContent).toBe('hr');
    expect(hr.querySelector('.data-card-id')).toBeNull();
  });

  it('says when nothing is there, nothing matches, or it is loading', async () => {
    mounted = await mount(DatasetsDashboard, props({ tables: [], loading: true }));
    expect(mounted.host.textContent).toContain('Loading tables…');
    await mounted.unmount();
    mounted = await mount(DatasetsDashboard, props({ tables: [] }));
    expect(mounted.host.textContent).toContain('No datasets yet');
    expect(titleBadge(mounted.host)).toBe('0 namespaces · 0 tables');
    await mounted.unmount();
    mounted = await mount(DatasetsDashboard, props({ filters: { namespaces: [], query: 'zzz' }, onClearFilters: vi.fn() }));
    expect(mounted.host.textContent).toContain('No table matches');
  });

  it('goes back to the namespaces from a namespace, by Datasets above its title', async () => {
    const onBack = vi.fn();
    mounted = await mount(DatasetsDashboard, props({ namespace: 'finance', onBack }));
    const back = mounted.host.querySelector('[data-action="back"]')!;
    const title = mounted.host.querySelector('h2')!;
    expect(back.getAttribute('aria-label')).toBe('Back to Datasets');
    expect(back.textContent).toContain('Datasets');
    expect(back.compareDocumentPosition(title) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await mounted.click(back);
    expect(onBack).toHaveBeenCalled();
    await mounted.unmount();
    mounted = await mount(DatasetsDashboard, props({ onBack }));
    expect(mounted.host.querySelector('[data-action="back"]')).toBeNull();
  });
});
