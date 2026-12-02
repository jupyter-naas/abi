// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ExplorerGraphMetrics, ExplorerOverview } from '@/lib/graph-explorer';
import { GraphDetail, KnowledgeGraphList, graphKpis, type KnowledgeGraphListProps } from './knowledge-graph-page';

// The instance views (vis-network, the inspector) are not what these tests look at.
vi.mock('./explorer-network', () => ({ ExplorerNetwork: () => null, preloadExplorerNetwork: () => Promise.resolve() }));
vi.mock('../instance-inspector', () => ({ InstanceInspector: () => null }));
vi.mock('./explorer-class-details', () => ({ ExplorerClassDetails: () => null }));
vi.mock('../individuals-table', () => ({ IndividualsTable: () => null }));

const KPIS = {
  instances: 90,
  named_individuals: 12,
  triples: 1200,
  classes: 4,
  predicates: 9,
  relations: 300,
  literal_values: 500,
  labeled_instances: 81,
};

const graph = (uri: string, label: string, role: string, extra: Partial<ExplorerGraphMetrics> = {}): ExplorerGraphMetrics => ({
  id: uri,
  uri,
  label,
  role_label: role,
  ...KPIS,
  ...extra,
});

const METRICS = [
  graph('https://ontology.example.org/graph/sales', 'Sales', 'data', { can_write: true, owner_workspace_id: 'ws-1' }),
  graph('https://ontology.example.org/graph/leads', 'Leads', 'data'),
  graph('https://ontology.example.org/graph/schema', 'Schema', 'schema'),
];

const overview = (metrics = METRICS, extra: Partial<ExplorerOverview> = {}): ExplorerOverview => ({
  graphs: metrics.map(({ id, uri, label, role_label }) => ({ id, uri, label, role_label })),
  selected_graphs: metrics.map((m) => m.uri),
  kpis: KPIS,
  graph_metrics: metrics,
  classes: [],
  permissions: { can_create_graph: true },
  ...extra,
});

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  localStorage.clear();
});

function listProps(overrides: Partial<KnowledgeGraphListProps> = {}): KnowledgeGraphListProps {
  return {
    target: { scope: 'workspace', workspaceId: 'ws-1' },
    overview: overview(),
    loading: false,
    error: null,
    filters: [],
    onOpen: vi.fn(),
    ...overrides,
  };
}

const text = (m: Mounted) => m.host.textContent ?? '';

describe('KnowledgeGraphList', () => {
  it('is a page header with the graphs counted, a New graph button and no KPIs', async () => {
    const onNewGraph = vi.fn();
    mounted = await mount(KnowledgeGraphList, listProps({ onNewGraph }));
    expect(mounted.host.querySelector('h2')?.textContent).toBe('Knowledge graph');
    expect(text(mounted)).toContain('3 graphs');
    for (const kpi of ['Label coverage', 'Named graphs', 'Breakdown']) expect(text(mounted)).not.toContain(kpi);
    const button = [...mounted.host.querySelectorAll('button')].find((b) => b.textContent?.includes('New graph'));
    await mounted.click(button ?? null);
    expect(onNewGraph).toHaveBeenCalled();
  });

  it('keeps the graph tiles in the gallery, grouped by role, a tile opening its graph', async () => {
    const onOpen = vi.fn();
    mounted = await mount(KnowledgeGraphList, listProps({ onOpen }));
    const tiles = [...mounted.host.querySelectorAll<HTMLButtonElement>('.graph-tile')];
    expect(tiles.map((t) => t.querySelector('strong')?.textContent)).toEqual(['Leads', 'Sales', 'Schema']);
    expect(tiles[1].textContent).toContain('1,200 triples');
    expect(tiles[1].textContent).toContain('90 instances');
    expect(text(mounted)).toMatch(/data\s*2/);
    await mounted.click(tiles[1]);
    expect(onOpen).toHaveBeenCalledWith('https://ontology.example.org/graph/sales');
  });

  it('counts the graphs left by the sidebar filters and says how to clear them', async () => {
    const onClearFilters = vi.fn();
    const sales = METRICS.slice(0, 1);
    mounted = await mount(KnowledgeGraphList, listProps({ overview: overview(sales), filters: [sales[0].uri], onClearFilters }));
    expect(text(mounted)).toContain('1 graph');
    expect(text(mounted)).toContain('Filtered:');
    const clear = [...mounted.host.querySelectorAll('button')].find((b) => b.textContent === 'Clear');
    await mounted.click(clear ?? null);
    expect(onClearFilters).toHaveBeenCalled();
  });

  it('says when the counts were computed, once none is pending (#1737)', async () => {
    const computedAt = new Date(Date.now() - 4 * 60_000).toISOString();
    mounted = await mount(KnowledgeGraphList, listProps({ overview: overview(METRICS, { computed_at: computedAt, pending: [] }) }));
    const note = mounted.host.querySelector('[data-testid="graphs-computed-at"]');
    expect(note?.textContent).toBe('Counts computed 4 min ago');
    expect(note?.getAttribute('title')).toBe(computedAt);
  });

  it('says nothing of when while graphs are being counted', async () => {
    mounted = await mount(
      KnowledgeGraphList,
      listProps({ overview: overview(METRICS, { computed_at: null, pending: [METRICS[0].uri] }) }),
    );
    expect(mounted.host.querySelector('[data-testid="graphs-computed-at"]')).toBeNull();
    expect(text(mounted)).toContain('Counting 1 of 3 graphs');
  });

  it('offers no New graph to a caller who may not create one', async () => {
    mounted = await mount(
      KnowledgeGraphList,
      listProps({ onNewGraph: vi.fn(), overview: overview(METRICS, { permissions: { can_create_graph: false } }) }),
    );
    expect(text(mounted)).not.toContain('New graph');
  });

  it('says when the graphs load, fail, or there are none', async () => {
    mounted = await mount(KnowledgeGraphList, listProps({ overview: null, loading: true }));
    expect(text(mounted)).toContain('Loading graphs');
    await mounted.unmount();
    const onRetry = vi.fn();
    mounted = await mount(KnowledgeGraphList, listProps({ overview: null, error: 'Could not load graph data.', onRetry }));
    expect(text(mounted)).toContain('Could not load graph data.');
    await mounted.click([...mounted.host.querySelectorAll('button')].find((b) => b.textContent === 'Retry') ?? null);
    expect(onRetry).toHaveBeenCalled();
    await mounted.unmount();
    mounted = await mount(KnowledgeGraphList, listProps({ overview: overview([]) }));
    expect(text(mounted)).toContain('No graphs yet');
  });

  it('renders the same page on the platform, without workspace-only properties', async () => {
    mounted = await mount(KnowledgeGraphList, listProps({ target: { scope: 'platform' } }));
    expect(mounted.host.querySelector('[data-scope="platform"]')).not.toBeNull();
    expect(mounted.host.querySelector('h2')?.textContent).toBe('Knowledge graph');
    expect(text(mounted)).toContain('3 graphs');
    expect(mounted.host.querySelectorAll('.graph-tile')).toHaveLength(3);
  });
});

describe('graphKpis', () => {
  it('reads the instances, triples and label coverage, then the breakdown', () => {
    const { summary, breakdown } = graphKpis(overview(METRICS.slice(0, 1)));
    expect(summary.map((k) => [k.label, k.value])).toEqual([
      ['Instances', '90'],
      ['Triples', '1,200'],
      ['Label coverage', '90%'],
    ]);
    expect(summary[2].note).toBe('81 labeled · 9 missing');
    expect(breakdown.map((k) => k.label)).toEqual([
      'Classes',
      'Named individuals',
      'Predicates',
      'Relationships',
      'Literal values',
    ]);
    expect(breakdown[3].value).toBe('300');
  });

  it('says a graph is still counted, not zero', () => {
    const counting = overview(METRICS.slice(0, 1), {
      kpis: { ...KPIS, instances: null, labeled_instances: null },
      pending: [METRICS[0].uri],
    });
    const { summary } = graphKpis(counting);
    expect(summary[0]).toMatchObject({ value: '—', note: 'Counting…' });
    expect(summary[2].value).toBe('—');
  });
});

describe('GraphDetail', () => {
  const props = (overrides: Partial<Parameters<typeof GraphDetail>[0]> = {}) => ({
    title: 'Sales',
    description: 'https://ontology.example.org/graph/sales',
    onBack: vi.fn(),
    overview: overview(METRICS.slice(0, 1)),
    tab: 'instances' as const,
    onTab: vi.fn(),
    detailsDisabled: true,
    children: null,
    ...overrides,
  });

  it('goes back with the arrow before the title', async () => {
    const onBack = vi.fn();
    mounted = await mount(GraphDetail, props({ onBack }));
    expect(mounted.host.querySelector('h2')?.textContent).toBe('Sales');
    await mounted.click(mounted.host.querySelector('[data-action="back"]'));
    expect(onBack).toHaveBeenCalled();
  });

  it('shows this graph\'s KPIs and breakdown', async () => {
    mounted = await mount(GraphDetail, props());
    for (const label of ['Instances', 'Triples', 'Label coverage', 'Classes', 'Named individuals', 'Predicates', 'Relationships', 'Literal values'])
      expect(text(mounted)).toContain(label);
    expect(text(mounted)).toContain('1,200');
    expect(text(mounted)).not.toContain('Named graphs');
  });

  it('switches Instances, Network and Details with the shared tabs', async () => {
    const onTab = vi.fn();
    mounted = await mount(GraphDetail, props({ onTab }));
    const tabs = [...mounted.host.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
    expect(tabs.map((t) => t.textContent)).toEqual(['Instances', 'Network', 'Details']);
    expect(tabs[0].getAttribute('aria-selected')).toBe('true');
    expect(tabs[2].disabled).toBe(true);
    expect(mounted.host.querySelector('.graph-explorer-canvas-tabs')).toBeNull();
    await mounted.click(tabs[1]);
    expect(onTab).toHaveBeenCalledWith('network');
  });

  it('shows no KPIs when the instances span several graphs', async () => {
    mounted = await mount(GraphDetail, props({ overview: null, title: 'All graphs' }));
    expect(text(mounted)).not.toContain('Label coverage');
    expect(mounted.host.querySelectorAll('[role="tab"]')).toHaveLength(3);
  });
});
