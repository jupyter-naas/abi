// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { DatasetInfo } from '@/stores/datasets';

const nav = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock('next/navigation', () => ({
  usePathname: () => '/workspace/ws-1/datasets',
  useRouter: () => nav,
}));

import { useDatasetsStore } from '@/stores/datasets';
import { useWorkspaceStore } from '@/stores/workspace';
import { DatasetsNamespaceGroups, filterDatasets } from './datasets-section';

const table = (namespace: string, name: string, columns: string[] = []): DatasetInfo => ({
  namespace,
  name,
  columns: columns.map((column) => ({ name: column })) as DatasetInfo['columns'],
  partitions: [],
  primary_key: [],
  snapshot_id: 1,
  location: '',
});
const TABLES = [
  table('finance', 'invoices', ['amount', 'customer']),
  table('finance', 'budgets'),
  table('hr', 'employees', ['salary']),
  table('sales', 'orders', ['customer']),
];

describe('filterDatasets', () => {
  it('keeps the namespaces picked, every one when none is', () => {
    expect(filterDatasets(TABLES, [], '').length).toBe(4);
    expect(filterDatasets(TABLES, ['finance', 'hr'], '').map((t) => t.name)).toEqual(['invoices', 'budgets', 'employees']);
  });

  it('searches a table by its name, its namespace or a column, every word', () => {
    expect(filterDatasets(TABLES, [], 'customer').map((t) => t.name)).toEqual(['invoices', 'orders']);
    expect(filterDatasets(TABLES, [], 'hr').map((t) => t.name)).toEqual(['employees']);
    expect(filterDatasets(TABLES, ['sales'], 'customer orders').map((t) => t.name)).toEqual(['orders']);
  });
});

let mounted: Mounted | null = null;

describe('Datasets in the sidebar', () => {
  beforeEach(() => {
    useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1' });
    useDatasetsStore.setState({
      datasets: TABLES,
      loading: false,
      error: null,
      workspaceId: 'ws-1',
      collapsedNamespaces: [],
      namespaceFilter: [],
      searchQuery: '',
      toggleNamespace: vi.fn(),
      fetchDatasets: vi.fn(async () => undefined),
    } as never);
  });
  afterEach(async () => {
    await mounted?.unmount();
    mounted = null;
    vi.unstubAllGlobals();
  });

  it('opens on Dashboard, with Ontology\'s filters, every namespace open, and a search that keeps what it finds', async () => {
    mounted = await mount(DatasetsNamespaceGroups, {});
    const dashboard = mounted.host.querySelector('button.shell-sidebar-home')!;
    expect(dashboard.textContent).toBe('All datasets');
    expect(dashboard.getAttribute('aria-current')).toBe('page');
    expect(mounted.host.querySelector('.search-picker-trigger')?.textContent).toContain('All namespaces');
    const rows = () => [...mounted!.host.querySelectorAll('.datasets-section-row')].map((r) => r.querySelector('.datasets-section-row__label')?.textContent);
    // Every namespace open by default.
    expect(rows()).toEqual(['invoices', 'budgets', 'employees', 'orders']);
    const search = mounted.host.querySelector<HTMLInputElement>('input[aria-label="Search tables"]')!;
    expect(search.placeholder).toBe('Search tables…');
    await mounted.type(search, 'customer');
    expect(rows()).toEqual(['invoices', 'orders']);
    // The search is the store's: the dashboard and its KPIs read the same one.
    expect(useDatasetsStore.getState().searchQuery).toBe('customer');
    await mounted.type(search, 'nothing-like-it');
    expect(mounted.host.textContent).toContain('No table matches');
    await act(async () => undefined);
  });

  it('lists the tables under their namespace, with no A–Z switch, and a namespace\'s name opens its gallery', async () => {
    mounted = await mount(DatasetsNamespaceGroups, {});
    expect(mounted.host.querySelector('[aria-label="Sidebar view"]')).toBeNull();
    const rows = [...mounted.host.querySelectorAll('.datasets-section-row__label')].map((r) => r.textContent);
    expect(rows).toEqual(['invoices', 'budgets', 'employees', 'orders']);
    await mounted.click(mounted.host.querySelector('[data-namespace-gallery="hr"]'));
    expect(nav.push).toHaveBeenCalledWith('/workspace/ws-1/datasets/hr');
  });

  it('shows a namespace label in the header and the picker, and keeps the identifier on hover', async () => {
    useDatasetsStore.setState({
      datasets: TABLES.map((row) => (row.namespace === 'finance' ? { ...row, namespace_label: 'Finance' } : row)),
    } as never);
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    mounted = await mount(DatasetsNamespaceGroups, {});
    const finance = mounted.host.querySelector('[data-namespace-gallery="finance"]')!;
    expect(finance.textContent).toBe('Finance');
    expect(finance.getAttribute('title')).toBe('finance');
    const hr = mounted.host.querySelector('[data-namespace-gallery="hr"]')!;
    expect(hr.textContent).toBe('hr');
    expect(hr.getAttribute('title')).toBe('hr');
    await mounted.click(mounted.host.querySelector('.search-picker-trigger'));
    const option = [...document.querySelectorAll('[role="option"]')].find((row) => row.textContent?.includes('Finance'));
    expect(option?.getAttribute('title')).toBe('finance');
    const search = mounted.host.querySelector<HTMLInputElement>('input[aria-label="Search tables"]')!;
    await mounted.type(search, 'Finance');
    const rows = [...mounted.host.querySelectorAll('.datasets-section-row__label')].map((row) => row.textContent);
    expect(rows).toEqual(['invoices', 'budgets']);
  });
});
