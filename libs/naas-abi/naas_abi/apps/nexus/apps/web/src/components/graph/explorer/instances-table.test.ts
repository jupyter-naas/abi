// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ApiDiscoveryInstance } from '../individuals-table';

const exports = vi.hoisted(() => [] as { headers: readonly string[]; rows: readonly (readonly string[])[]; name: string }[]);
vi.mock('@/components/settings/users-table/users-table-export', async (actual) => ({
  ...(await actual<typeof import('@/components/settings/users-table/users-table-export')>()),
  downloadTableExport: (headers: readonly string[], rows: readonly (readonly string[])[], _format: string, name: string) =>
    exports.push({ headers, rows, name }),
}));

const { InstancesTable, instanceCell } = await import('./instances-table');

const SALES = 'https://ontology.example.org/graph/sales';
const LEADS = 'https://ontology.example.org/graph/leads';
const instance = (uri: string, label: string, extra: Partial<ApiDiscoveryInstance> = {}): ApiDiscoveryInstance => ({
  uri: `https://ontology.example.org/id/${uri}`,
  graph_uri: SALES,
  label,
  class_uri: 'https://ontology.example.org/Person',
  class_label: 'Person',
  properties: {},
  domain_relations_count: 2,
  range_relations_count: 1,
  properties_count: 3,
  ...extra,
});
const ROWS = [
  instance('b', 'Bravo', { domain_relations_count: 10 }),
  instance('a', 'Alpha', { graph_uri: LEADS, class_label: 'Company', class_uri: 'https://ontology.example.org/Company' }),
  instance('c', '', { properties: { 'http://www.w3.org/2000/01/rdf-schema#label': 'Charlie' } }),
];
const LABELS = { [SALES]: 'Sales', [LEADS]: 'Leads' };

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  exports.length = 0;
  document.body.innerHTML = '';
});

const props = (overrides: Partial<Parameters<typeof InstancesTable>[0]> = {}) => ({
  instances: ROWS,
  graphLabels: LABELS,
  showGraph: false,
  exportName: 'instances_Sales',
  ...overrides,
});
const q = (selector: string) => mounted!.host.querySelector<HTMLElement>(selector);
const headers = () => [...mounted!.host.querySelectorAll('thead th')].map((th) => th.textContent);
const labels = () => [...mounted!.host.querySelectorAll('tbody tr')].map((tr) => tr.querySelector('td')?.textContent);

describe('the Instances table, as the Datasets table', () => {
  it('is the settings table: headers that sort and filter, Export, the rows shown', async () => {
    mounted = await mount(InstancesTable, props());
    expect(q('table.org-settings-users-table')).not.toBeNull();
    expect(q('.org-settings-users-table-wrap')).not.toBeNull();
    expect(headers()).toEqual(['Label', 'Class', 'URI', 'Bucket', 'Outgoing', 'Incoming', 'Properties']);
    for (const column of ['label', 'class', 'uri', 'outgoing']) {
      expect(q(`[data-sort="${column}"]`)).not.toBeNull();
      expect(q(`[data-filter-trigger="${column}"]`)).not.toBeNull();
    }
    expect(q('[data-action="export"]')).not.toBeNull();
    expect(q('[data-field="instances-shown"]')?.textContent).toContain('3 instances on this page');
    expect(q('[data-field="instances-shown"]')?.textContent).toContain('headers sort and filter this page');
    // Sorted by label, the rdfs:label read when the label is empty.
    expect(labels()).toEqual(['Alpha', 'Bravo', 'Charlie']);
    await mounted.click(q('[data-sort="label"]'));
    expect(labels()).toEqual(['Charlie', 'Bravo', 'Alpha']);
    // Counts sort as numbers.
    await mounted.click(q('[data-sort="outgoing"]'));
    await mounted.click(q('[data-sort="outgoing"]'));
    expect(labels()[0]).toBe('Bravo');
  });

  it('shows the cells as the Datasets grid: numbers, null, the URI compacted with the full one in its title', async () => {
    mounted = await mount(InstancesTable, props());
    const row = q('tbody tr');
    const cells = [...row!.querySelectorAll('td')];
    expect(cells[2].textContent).toBe('a');
    expect(cells[2].getAttribute('title')).toBe('https://ontology.example.org/id/a');
    expect(cells[3].querySelector('.data-grid-null')?.textContent).toBe('null');
    expect(cells[4].querySelector('.data-grid-number')?.textContent).toBe('2');
  });

  it('adds the Graph column when the rows span several graphs', async () => {
    mounted = await mount(InstancesTable, props({ showGraph: true }));
    expect(headers()).toEqual(['Label', 'Class', 'Graph', 'URI', 'Bucket', 'Outgoing', 'Incoming', 'Properties']);
    expect(q('tbody tr td:nth-child(3)')?.textContent).toBe('Leads');
    expect(q('[data-filter-trigger="graph"]')).not.toBeNull();
  });

  it('opens an instance from its row or its label, and marks it', async () => {
    const onOpen = vi.fn();
    mounted = await mount(InstancesTable, props({ onOpen }));
    await mounted.click(q('tbody tr td:nth-child(2)'));
    expect(onOpen).toHaveBeenCalledWith(ROWS[1]);
    await mounted.click(q('tbody tr:nth-child(2) [data-action="open-instance"]'));
    expect(onOpen).toHaveBeenCalledTimes(2);
    expect(onOpen).toHaveBeenLastCalledWith(ROWS[0]);
    await mounted.unmount();
    mounted = await mount(InstancesTable, props({ onOpen, selected: ROWS[0] }));
    expect(q('tbody tr[data-selected]')?.textContent).toContain('Bravo');
  });

  it('reads only, without an open handler', async () => {
    mounted = await mount(InstancesTable, props());
    expect(q('[data-action="open-instance"]')).toBeNull();
    expect(q('.knowledge-graph-instance-row')).toBeNull();
  });

  it('says when no row matches the filters, and clears them', async () => {
    mounted = await mount(InstancesTable, props());
    await mounted.click(q('[data-filter-trigger="label"]'));
    const add = document.querySelector('[data-testid="column-filter-add-condition-label"]');
    if (!document.querySelector('[data-testid="column-filter-value-label-0"]')) await mounted.click(add);
    await mounted.type(document.querySelector('[data-testid="column-filter-value-label-0"]'), 'zzz');
    expect(q('.org-settings-users-no-match')?.textContent).toBe('No instances match the current search and filters');
    await mounted.click(q('[data-action="clear-filters"]'));
    expect(labels()).toEqual(['Alpha', 'Bravo', 'Charlie']);
  });

  it('exports the rows shown, full URIs and graph names included', async () => {
    mounted = await mount(InstancesTable, props({ showGraph: true }));
    // Export's menu items call it; the menu itself is Radix's.
    const cells = ROWS.map((row) => instanceCell(row, 'graph', LABELS));
    expect(cells).toEqual(['Sales', 'Leads', 'Sales']);
    const trigger = q('[data-action="export"]') as HTMLButtonElement;
    expect(trigger.disabled).toBe(false);
    await mounted.click(trigger);
    trigger.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0 }));
    await mounted.flush();
    const csv = [...document.querySelectorAll('.org-settings-users-export-item')].find((item) => item.textContent === 'CSV');
    expect(csv).toBeTruthy();
    await mounted.click(csv ?? null);
    expect(exports[0].headers).toEqual(['Label', 'Class', 'Graph', 'URI', 'Bucket', 'Outgoing', 'Incoming', 'Properties']);
    expect(exports[0].rows[0]).toEqual(['Alpha', 'Company', 'Leads', 'https://ontology.example.org/id/a', '', '2', '1', '3']);
    expect(exports[0].name).toMatch(/^instances_Sales_\d{4}-\d{2}-\d{2}$/);
  });
});
