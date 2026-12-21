import { describe, expect, it } from 'vitest';
import { sanitizeViews } from '@/components/database-view/use-database-views';
import { namespaceGroups, namespaceRecords, namespacesSchema, namespaceViews } from './namespaces-database';
import { testDatasetsFormat } from './datasets-format.testkit';
import type { DatasetInfo } from './datasets-types';

const table = (namespace: string, name: string, extra: Partial<DatasetInfo> = {}): DatasetInfo => ({
  namespace,
  name,
  columns: [],
  partitions: [],
  primary_key: [],
  snapshot_id: 1,
  location: '',
  rows: null,
  ...extra,
});

const GROUPS: [string, DatasetInfo[]][] = [
  ['finance', [table('finance', 'invoices', { rows: 10, updated_at: '2026-11-01T00:00:00Z', size_bytes: 100 }), table('finance', 'budgets', { rows: 5, updated_at: '2026-12-01T00:00:00Z' })]],
  ['hr', [table('hr', 'employees', { rows: 200 })]],
  ['sales', [table('sales', 'orders')]],
];

const NAMESPACE_VIEWS = namespaceViews({ gallery: 'Gallery', table: 'Table', list: 'List' });
const SCHEMA = namespacesSchema(testDatasetsFormat(), (key) => key);

const view = (patch: Partial<ReturnType<typeof NAMESPACE_VIEWS.createView>> = {}) => ({
  id: 'v',
  ...NAMESPACE_VIEWS.createView('table', 'Table'),
  ...patch,
});

describe('the namespaces database', () => {
  it('reads a namespace\'s figures off its tables', () => {
    const [finance, , sales] = namespaceRecords(GROUPS, (ns) => (ns === 'hr' ? 'people' : null));
    expect(finance).toMatchObject({ name: 'finance', rows: 15, sizeBytes: 100, updatedAt: '2026-12-01T00:00:00Z', module: null });
    expect(sales.rows).toBeNull();
    expect(namespaceRecords(GROUPS, () => 'm')[1].module).toBe('m');
  });

  it('searches a namespace by its name or one of its tables', () => {
    const records = namespaceRecords(GROUPS);
    const names = (search: string) => namespaceGroups(SCHEMA, records, view(), search).flatMap((g) => g.records.map((r) => r.name));
    expect(names('employ')).toEqual(['hr']);
    expect(names('fin')).toEqual(['finance']);
    expect(names('')).toEqual(['finance', 'hr', 'sales']);
  });

  it('sorts rows as numbers, not as text', () => {
    const records = namespaceRecords(GROUPS);
    const sorted = namespaceGroups(SCHEMA, records, view({ sort: { property: 'rows', direction: 'desc' } }), '')[0].records;
    expect(sorted.map((r) => r.name)).toEqual(['hr', 'finance', 'sales']);
  });

  it('filters on the module', () => {
    const records = namespaceRecords(GROUPS, (ns) => (ns === 'hr' ? 'people' : null));
    const filters = [{ id: 'f', property: 'module' as const, operator: 'is' as const, value: 'people' }];
    expect(namespaceGroups(SCHEMA, records, view({ filters }), '')[0].records.map((r) => r.name)).toEqual(['hr']);
  });

  it('applies the table\'s column filters: ticked values, and a condition', () => {
    const records = namespaceRecords(GROUPS, (ns) => (ns === 'sales' ? null : 'people'));
    const names = (columnFilters: Parameters<typeof namespaceGroups>[2]['columnFilters']) =>
      namespaceGroups(SCHEMA, records, view({ columnFilters }), '').flatMap((g) => g.records.map((r) => r.name));
    expect(names({ module: { selected: ['people'] } })).toEqual(['finance', 'hr']);
    expect(names({ name: { conditions: [{ operator: 'contains', value: 'an' }] } })).toEqual(['finance']);
    expect(names({ module: { selected: [] } })).toEqual(['finance', 'hr', 'sales']);
  });

  it('keeps a saved view\'s column filters, on known properties only', () => {
    const [saved] = sanitizeViews(
      [{ id: '1', name: 'Table', type: 'table', visible: [], filters: [], sort: null, groupBy: null,
         columnFilters: { module: { selected: ['people'] }, nope: { selected: ['x'] } } }],
      NAMESPACE_VIEWS,
    )!;
    expect(saved.columnFilters).toEqual({ module: { selected: ['people'] } });
  });
});
