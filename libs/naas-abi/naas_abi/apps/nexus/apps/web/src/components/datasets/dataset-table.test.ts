// @vitest-environment jsdom
import { act, createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { gridFooter as gridFooterIn, type GridT } from './data-grid';
import { formatUpdated as formatUpdatedIn } from './datasets-format';
import { testDatasetsFormat } from './datasets-format.testkit';
import { testTranslator } from '@/i18n/testing';
import { DatasetsApiError, type DatasetsApi } from './datasets-api';
import { DatasetTablePage, type DatasetTablePageProps } from './dataset-table-page';
import { defaultSql, resultGrid, tabFromParams, tableStats, withTab } from './dataset-table-model';

const GRID = testTranslator('en', 'datasets.grid') as unknown as GridT;
const gridFooter = (shown: number, total?: number | null) => gridFooterIn(GRID, shown, total);
const formatUpdated = (iso: string | null, now: number) => formatUpdatedIn(testDatasetsFormat('en'), iso, now);
import type { DatasetInfo, DatasetQueryResult } from './datasets-types';

const nav = vi.hoisted(() => ({ search: '', replaced: [] as string[] }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: () => undefined, replace: (to: string) => nav.replaced.push(to) }),
  usePathname: () => '/workspace/ws/datasets/clockify/entries',
  useSearchParams: () => new URLSearchParams(nav.search),
}));

const INFO: DatasetInfo = {
  namespace: 'clockify',
  name: 'entries',
  columns: [
    { name: 'id', type: 'bigint' },
    { name: 'project', type: 'varchar' },
  ],
  partitions: [{ column: 'project', transform: 'identity' }],
  primary_key: ['id'],
  snapshot_id: 7,
  location: '',
};

const result = (rows: Record<string, unknown>[], truncated = false): DatasetQueryResult => ({
  columns: ['id', 'project'],
  rows,
  truncated,
  limit: rows.length,
});

function fakeApi(overrides: Partial<DatasetsApi> = {}): DatasetsApi {
  return {
    scope: 'workspace',
    list: vi.fn(async () => []),
    describe: vi.fn(async () => INFO),
    preview: vi.fn(async () => result([{ id: 1, project: 'nexus' }, { id: 2, project: 'abi' }])),
    query: vi.fn(async () => result([{ id: 3, project: 'demo' }])),
    history: vi.fn(async () => []),
    ...overrides,
  };
}

describe('the tab and the URL', () => {
  it('reads a known tab, else the first one', () => {
    const ids = ['schema', 'sql', 'data', 'history'];
    expect(tabFromParams(new URLSearchParams('tab=sql'), ids)).toBe('sql');
    expect(tabFromParams(new URLSearchParams('tab=history'), ids)).toBe('history');
    expect(tabFromParams(new URLSearchParams('tab=nope'), ids)).toBe('schema');
    expect(tabFromParams(null, ids)).toBe('schema');
  });

  it('writes the tab, keeps the other parameters and drops the default', () => {
    const params = new URLSearchParams('namespace=clockify&table=entries&tab=sql');
    expect(withTab(params, 'data')).toBe('namespace=clockify&table=entries&tab=data');
    expect(withTab(params, 'schema')).toBe('namespace=clockify&table=entries');
  });
});

describe('tableStats', () => {
  it('is "—" material when nothing is known', () => {
    expect(tableStats({ ...INFO, primary_key: [] }, null)).toEqual({
      rows: null,
      columns: 2,
      primaryKey: [],
      updatedAt: null,
      sizeBytes: null,
    });
  });

  it('takes rows, size and updated from the list when the description has none', () => {
    const listed = { ...INFO, rows: 320_000, size_bytes: 1_500_000, updated_at: '2026-11-30T10:00:00Z' };
    expect(tableStats(INFO, listed)).toMatchObject({ rows: 320_000, sizeBytes: 1_500_000, updatedAt: '2026-11-30T10:00:00Z' });
    expect(tableStats({ ...INFO, rows: 12 }, listed).rows).toBe(12);
    expect(tableStats(INFO, { ...listed, rows: -1, size_bytes: null }).rows).toBeNull();
  });

  it('says when it last changed', () => {
    const now = Date.parse('2026-12-01T12:00:00Z');
    expect(formatUpdated(null, now)).toBe('—');
    expect(formatUpdated('not a date', now)).toBe('—');
    expect(formatUpdated('2026-12-01T11:59:40Z', now)).toBe('just now');
    expect(formatUpdated('2026-12-01T11:15:00Z', now)).toBe('45 min. ago');
    expect(formatUpdated('2026-12-01T07:00:00Z', now)).toBe('5 hr. ago');
    expect(formatUpdated('2026-11-29T12:00:00Z', now)).toBe('2 days ago');
    expect(formatUpdated('2026-10-02T12:00:00Z', now)).toBe('Oct 2, 2026');
  });
});

describe('grid helpers', () => {
  it('quotes the table in the default SQL', () => {
    expect(defaultSql('entries')).toBe('SELECT * FROM "entries" LIMIT 100');
    expect(defaultSql('we"ird')).toBe('SELECT * FROM "we""ird" LIMIT 100');
  });

  it('turns a result into typed columns and row arrays', () => {
    expect(resultGrid(result([{ id: 1, project: 'x' }]), INFO.columns)).toEqual({
      columns: [
        { name: 'id', type: 'bigint' },
        { name: 'project', type: 'varchar' },
      ],
      rows: [[1, 'x']],
    });
  });

  it('says "100 of N rows" when N is known and larger', () => {
    expect(gridFooter(100, 320_000)).toBe('100 of 320,000 rows');
    expect(gridFooter(2, null)).toBe('2 rows');
    expect(gridFooter(1, 1)).toBe('1 row');
  });
});

describe('DatasetTablePage', () => {
  let view: Mounted | null = null;
  const open = async (props: Partial<DatasetTablePageProps> = {}) => {
    view = await mount(DatasetTablePage, { api: fakeApi(), namespace: 'clockify', name: 'entries', ...props });
    await view.flush();
    return view;
  };
  const tab = (label: string) =>
    [...(view?.host.querySelectorAll('[role="tab"]') ?? [])].find((node) => node.textContent?.startsWith(label)) ?? null;
  const button = (label: string) =>
    [...(view?.host.querySelectorAll('button') ?? [])].find((node) => node.textContent?.trim() === label) ?? null;
  const kpi = (label: string) =>
    [...(view?.host.querySelectorAll('.dataset-table-stats > div') ?? [])].find((node) => node.textContent?.startsWith(label))
      ?.querySelector('p:nth-child(2)')?.textContent;

  beforeEach(() => {
    nav.search = '';
    nav.replaced = [];
  });
  afterEach(async () => {
    await view?.unmount();
    view = null;
  });

  it('opens on Schema, without reading the rows', async () => {
    const api = fakeApi();
    await open({ api });
    expect(tab('Schema')?.getAttribute('aria-selected')).toBe('true');
    const labels = [...(view?.host.querySelectorAll('[role="tab"]') ?? [])].map((t) => t.textContent?.replace(/\d+$/, ''));
    expect(labels).toEqual(['Schema', 'SQL', 'Table']);
    expect(api.preview).not.toHaveBeenCalled();
  });

  it('sorts the schema by a header, one row per column, with no search nor export', async () => {
    await open();
    const names = () => [...(view?.host.querySelectorAll('[data-schema-table] tbody tr[data-column]') ?? [])].map((r) => r.getAttribute('data-column'));
    expect(names()).toEqual(['id', 'project']);
    await view?.click(view?.host.querySelector('[data-schema-table] [data-sort="type"]'));
    await view?.click(view?.host.querySelector('[data-schema-table] [data-sort="type"]'));
    expect(names()).toEqual(['project', 'id']);
    expect(view?.host.querySelector('[data-schema-table] [data-action="export"]')).toBeNull();
    expect(view?.host.querySelector('[data-schema-table] input[type="search"], [data-schema-table] input')).toBeNull();
  });

  it('shows Data: the stat strip, then the first rows and "of N rows"', async () => {
    nav.search = 'tab=data';
    await open({ listed: { ...INFO, rows: 320_000 } });
    expect(view?.host.textContent).toContain('Datasets›clockify›entries');
    expect(kpi('Rows')).toBe('320,000');
    expect(kpi('Columns')).toBe('2');
    expect(kpi('Key')).toBe('id');
    expect(kpi('Updated')).toBe('—');
    expect(kpi('Volume')).toBe('—');
    expect(view?.host.querySelectorAll('.dataset-table-stats svg')).toHaveLength(0);
    expect(tab('Table')?.getAttribute('aria-selected')).toBe('true');
    expect(view?.host.querySelectorAll('[data-data-table] tbody tr[data-row]')).toHaveLength(2);
    expect(view?.host.querySelector('[data-data-table] .data-grid-footer')?.textContent).toBe('2 of 320,000 rows');
    // Export, no search: the preview is a sample.
    expect(view?.host.querySelector('[data-data-table] [data-action="export"]')).not.toBeNull();
    expect(view?.host.querySelector('[data-data-table] input')).toBeNull();
    expect(view?.host.querySelector('[data-data-table] [data-sort="row"]')).not.toBeNull();
  });

  it('Export connects the table to Excel and Power BI, from a workspace', async () => {
    nav.search = 'tab=data';
    await open({ connectFrom: 'ws-1' });
    await act(async () => {
      view!.host
        .querySelector('[data-data-table] [data-action="export"]')!
        .dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    });
    expect([...document.querySelectorAll('[role="menuitem"]')].map((item) => item.textContent)).toEqual([
      'CSV',
      'Excel (.xlsx)',
      'Connect to Excel / Power BIStays up to date with the table',
    ]);
  });

  it('shows "—" for unknown rows and the tab from the URL', async () => {
    nav.search = 'tab=schema';
    await open();
    expect(kpi('Rows')).toBe('—');
    expect(tab('Schema')?.getAttribute('aria-selected')).toBe('true');
    const rows = view?.host.querySelectorAll('[data-schema-table] tbody tr[data-column]') ?? [];
    expect([...rows].map((r) => [...r.querySelectorAll('td')].map((td) => td.textContent))).toEqual([
      ['1', 'id', 'bigint', ' key', ''],
      ['2', 'project', 'varchar', '', 'partition'],
    ]);
  });

  it('puts the tab picked in the URL', async () => {
    await open();
    await view?.click(tab('SQL'));
    expect(nav.replaced).toEqual(['/workspace/ws/datasets/clockify/entries?tab=sql']);
    await view?.unmount();
    nav.search = 'tab=sql&snapshot=3';
    await open();
    await view?.click(tab('Table'));
    expect(nav.replaced.at(-1)).toBe('/workspace/ws/datasets/clockify/entries?tab=data&snapshot=3');
    await view?.click(tab('Schema'));
    expect(nav.replaced.at(-1)).toBe('/workspace/ws/datasets/clockify/entries?snapshot=3');
  });

  it('runs the SQL and shows its rows', async () => {
    nav.search = 'tab=sql';
    const api = fakeApi();
    await open({ api });
    const editor = view?.host.querySelector('textarea') as HTMLTextAreaElement;
    expect(editor.value).toBe('SELECT * FROM "entries" LIMIT 100');
    await view?.type(editor, 'SELECT id FROM "entries"');
    await view?.click(button('Run'));
    await view?.flush();
    expect(api.query).toHaveBeenCalledWith('clockify', 'SELECT id FROM "entries"', { snapshotId: null });
    expect(view?.host.querySelectorAll('.data-grid-table tbody tr')).toHaveLength(1);
    expect(view?.host.querySelector('[role="alert"]')).toBeNull();
  });

  it('runs on ⌘↵ / Ctrl↵', async () => {
    nav.search = 'tab=sql';
    const api = fakeApi();
    await open({ api });
    const editor = view?.host.querySelector('textarea') as HTMLTextAreaElement;
    await act(async () => {
      editor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true }));
    });
    await view?.flush();
    expect(api.query).toHaveBeenCalledTimes(1);
  });

  it('shows the error of a failed query', async () => {
    nav.search = 'tab=sql';
    await open({ api: fakeApi({ query: vi.fn(async () => Promise.reject(new DatasetsApiError('Only SELECT is allowed', 400))) }) });
    await view?.click(button('Run'));
    await view?.flush();
    expect(view?.host.querySelector('[role="alert"]')?.textContent).toBe('Only SELECT is allowed');
    expect(view?.host.querySelector('.data-grid-table')).toBeNull();
  });

  it('says when the results are truncated', async () => {
    nav.search = 'tab=sql';
    await open({ api: fakeApi({ query: vi.fn(async () => result([{ id: 1, project: 'a' }], true)) }) });
    await view?.click(button('Run'));
    await view?.flush();
    expect(view?.host.textContent).toContain('The first 1 rows only.');
  });

  it('shows the SQL to copy, not to run, on Platform', async () => {
    nav.search = 'tab=sql';
    await open({ api: fakeApi({ scope: 'platform' }) });
    expect(button('Run')).toBeNull();
    expect(button('Copy SQL')).not.toBeNull();
    expect((view?.host.querySelector('textarea') as HTMLTextAreaElement).readOnly).toBe(true);
  });

  it('says a table that is not there is not found', async () => {
    await open({ api: fakeApi({ describe: vi.fn(async () => Promise.reject(new DatasetsApiError('Not found', 404))) }) });
    expect(view?.host.textContent).toContain('Table not found');
    expect(view?.host.querySelector('[role="tablist"]')).toBeNull();
  });

  it('shows a failed preview as an error, an empty table as empty', async () => {
    nav.search = 'tab=data';
    await open({ api: fakeApi({ preview: vi.fn(async () => Promise.reject(new DatasetsApiError('Catalog down', 503))) }) });
    expect(view?.host.querySelector('[role="alert"]')?.textContent).toBe('Catalog down');
    await view?.unmount();
    await open({ api: fakeApi({ preview: vi.fn(async () => result([])) }) });
    expect(view?.host.textContent).toContain('No rows yet');
  });

  it('renders a tab the page adds, with the table in its context', async () => {
    nav.search = 'tab=history&snapshot=4';
    await open({
      extraTabs: [
        {
          id: 'history',
          label: 'History',
          render: ({ namespace, name, snapshotId, info }) =>
            createElement('p', { id: 'history' }, `${namespace}.${name} @${snapshotId} ${info?.columns.length}`),
        },
      ],
    });
    expect(tab('History')?.getAttribute('aria-selected')).toBe('true');
    expect(view?.host.querySelector('#history')?.textContent).toBe('clockify.entries @4 2');
  });

  it('reads the preview as of the snapshot in the URL', async () => {
    nav.search = 'tab=data&snapshot=4';
    const api = fakeApi();
    await open({ api });
    expect(api.preview).toHaveBeenCalledWith('clockify', 'entries', { limit: 100, snapshotId: 4 }, expect.anything());
    expect(view?.host.textContent).toContain('The table as of snapshot 4.');
  });
});
