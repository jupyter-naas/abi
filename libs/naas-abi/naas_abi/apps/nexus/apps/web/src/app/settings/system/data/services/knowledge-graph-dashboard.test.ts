// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ExplorerOverview } from '@/lib/graph-explorer';

const nav = vi.hoisted(() => ({ query: '', push: vi.fn() }));
const reads = vi.hoisted(() => [] as { endpoint: string; body: Record<string, unknown> }[]);

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: nav.push }),
  usePathname: () => '/settings/data/knowledge-graph',
  useSearchParams: () => new URLSearchParams(nav.query),
}));

const SALES = 'https://ontology.example.org/graph/sales';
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
const OVERVIEW: ExplorerOverview = {
  graphs: [{ id: 'sales', uri: SALES, label: 'Sales', role_label: 'data' }],
  selected_graphs: [SALES],
  kpis: KPIS,
  graph_metrics: [{ id: 'sales', uri: SALES, label: 'Sales', role_label: 'data', owner_workspace_id: 'ws-1', owner_workspace_name: 'Acme', ...KPIS }],
  classes: [],
};

const REFUSED = 'https://ontology.example.org/graph/refused';
const INSTANCES = {
  items: [
    { uri: 'https://ontology.example.org/id/acme', graph_uri: SALES, label: 'Acme', class_uri: 'https://ontology.example.org/Company', class_label: 'Company', properties: {} },
  ],
  has_more: false,
};

vi.mock('@/hooks/use-graph-request', () => ({
  // Explore reads its seed and its neighbours step by step, outside the hook.
  readGraph: async (endpoint: string, payload: string) => {
    reads.push({ endpoint, body: JSON.parse(payload) });
    if (endpoint.endsWith('network')) return { items: INSTANCES.items, neighbors: [], relations: [], has_more: false };
    return endpoint.endsWith('instances') ? INSTANCES : { items: [], has_more: false };
  },
  useGraphRequest: (endpoint: string, body: Record<string, unknown>, enabled = true) => {
    if (enabled) reads.push({ endpoint, body });
    if ((body.graph_uris as string[] | undefined)?.includes(REFUSED))
      return { data: null, error: 'refused', unavailable: enabled, loading: false, retry: () => undefined, refresh: () => undefined };
    const data = enabled && endpoint.endsWith('overview') ? OVERVIEW : enabled && endpoint.endsWith('catalog') ? { graphs: OVERVIEW.graphs, selected_graphs: [], classes: [] } : enabled && endpoint.endsWith('instances') ? INSTANCES : null;
    return { data, error: null, unavailable: false, loading: false, retry: () => undefined, refresh: () => undefined };
  },
}));
vi.mock('@/components/graph/instance-inspector', () => ({ InstanceInspector: () => null }));
// jsdom draws no canvas (React Flow needs ResizeObserver): the workspace's data is what is checked.
vi.mock('@/components/graph/explorer/graph-flow-canvas', () => ({ GraphFlowCanvas: () => null }));
const snapshotReads = vi.hoisted(() => ({ count: 0 }));
vi.mock('./knowledge-graph-snapshots-api', () => ({
  loadSnapshots: async () => {
    snapshotReads.count += 1;
    return { ok: true, data: { available: true, supported: true, jobs_available: true, schedule: null, time_zone: null, retention: 7, snapshots: [], runs: [] } };
  },
  takeSnapshot: async () => ({ ok: true, data: { run_id: 'r', job: 'triple_store_snapshot' } }),
  restoreSnapshot: async () => ({ ok: true, data: { run_id: 'r', job: 'triple_store_restore' } }),
}));

const { PlatformKnowledgeGraph } = await import('./knowledge-graph-dashboard');

let mounted: Mounted | null = null;
beforeEach(() => {
  reads.length = 0;
  nav.push.mockReset();
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  nav.query = '';
});

describe('Platform Settings › Data › Knowledge graph', () => {
  it('renders the workspace page over every graph, through the admin routes', async () => {
    mounted = await mount(PlatformKnowledgeGraph, {});
    const page = mounted.host.querySelector('.knowledge-graph-page');
    expect(page?.getAttribute('data-scope')).toBe('platform');
    expect(page?.querySelector('h2')?.textContent).toBe('Knowledge graph');
    expect(page?.textContent).toContain('1 graph');
    expect(mounted.host.querySelectorAll('.data-card[data-graph]')).toHaveLength(1);
    // No workspace is named: the platform reads its own routes.
    expect(reads.map((r) => r.endpoint)).toEqual(expect.arrayContaining(['admin/explorer/catalog', 'admin/explorer/overview']));
    expect(reads.every((r) => !('workspace_id' in r.body))).toBe(true);
    // Graphs are created in a workspace: no New graph here.
    expect(mounted.host.textContent).not.toContain('New graph');
    // The store's snapshots follow the graphs.
    expect(mounted.host.querySelector('.kg-snapshots h3')?.textContent).toBe('Snapshots');
  });

  it('keeps the browser for raw changes', async () => {
    mounted = await mount(PlatformKnowledgeGraph, {});
    const browse = [...mounted.host.querySelectorAll('button')].find((b) => b.textContent?.includes('Browse and edit'));
    await mounted.click(browse ?? null);
    expect(nav.push).toHaveBeenCalledWith('/settings/data/knowledge-graph?browse=1');
  });

  it('opens a graph on its detail page: its figures as badges, its universe and composition, no instances table', async () => {
    mounted = await mount(PlatformKnowledgeGraph, {});
    await mounted.click(mounted.host.querySelector('.data-card[data-graph]'));
    const target = nav.push.mock.calls[0][0] as string;
    expect(target.startsWith('/settings/data/knowledge-graph?')).toBe(true);
    await mounted.unmount();
    nav.query = target.split('?')[1];
    mounted = await mount(PlatformKnowledgeGraph, {});
    expect(mounted.host.querySelector('h2')?.textContent).toBe('Sales');
    // A graph's page shows the graph, not the store's snapshots.
    expect(mounted.host.querySelector('.kg-snapshots')).toBeNull();
    // Opened as an ontology is: Overview first; triples and individuals beside the name, no KPI cards.
    expect([...mounted.host.querySelectorAll('[role="tab"]')].map((tab) => tab.textContent)).toEqual(['Overview', 'Instances', 'Details']);
    expect([...mounted.host.querySelectorAll('.graph-heading-badge')].map((badge) => badge.textContent)).toEqual(['1,200 triples', '90 instances']);
    expect(mounted.host.querySelector('[aria-label="Graph KPIs"]')).toBeNull();
    // Then what the graph is made of, from the read model: no instances table, no instances read.
    expect(mounted.host.querySelector('[aria-label="Knowledge composition"]')?.textContent).toContain('BFO 7 buckets');
    expect(mounted.host.querySelector('[data-instances-table]')).toBeNull();
    expect(reads.some((r) => r.endpoint === 'admin/explorer/instances')).toBe(false);
  });

  it('lists the individuals in Instances\' Table, after the graph views, with Export', async () => {
    nav.query = `graph=${encodeURIComponent(SALES)}&view=individuals&mode=table`;
    mounted = await mount(PlatformKnowledgeGraph, {});
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mounted.host.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toBe('Instances');
    expect(reads.some((r) => r.endpoint === 'admin/explorer/instances' && (r.body.graph_uris as string[])[0] === SALES)).toBe(true);
    // The platform reads only: the table, Export above it, no individual page to open.
    expect(mounted.host.querySelector('tbody tr')?.textContent).toContain('Acme');
    // One bar: the graph's views lead, then the database's (Timeline hidden until #2028).
    const viewTabs = [...mounted.host.querySelectorAll('[data-testid^="view-tab-"]')].map((tab) => tab.getAttribute('data-testid'));
    expect(viewTabs).toEqual(expect.arrayContaining(['view-tab-explore', 'view-tab-clusters', 'view-tab-paths']));
    expect(viewTabs).not.toContain('view-tab-timeline');
    expect(mounted.host.querySelectorAll('[data-action="export"]')).toHaveLength(1);
    expect(mounted.host.querySelector('.graph-tabs-page .ontology-page-heading [data-action="export"]')).toBeNull();
  });

  it('shows a class\'s instances alone: no graph KPIs, no overview read', async () => {
    const company = 'https://ontology.example.org/Company';
    nav.query = `graph=${encodeURIComponent(SALES)}&class=${encodeURIComponent(company)}&view=instances`;
    mounted = await mount(PlatformKnowledgeGraph, {});
    expect(mounted.host.querySelector('.graph-kpis')).toBeNull();
    expect(mounted.host.textContent).not.toContain('Label coverage');
    expect(reads.some((r) => r.endpoint.endsWith('overview'))).toBe(false);
    const instances = reads.filter((r) => r.endpoint === 'admin/explorer/instances');
    expect(instances.at(-1)?.body.class_uris).toEqual([company]);
    expect(mounted.host.querySelector('tbody tr td')?.textContent).toBe('Acme');
    expect(mounted.host.querySelector('[data-view-bar] [data-action="export"]')).not.toBeNull();
  });

  it('says a graph the caller may not read is not available, without its address nor its tools', async () => {
    nav.query = `graph=${encodeURIComponent(REFUSED)}&view=instances`;
    mounted = await mount(PlatformKnowledgeGraph, {});
    expect(mounted.host.querySelector('[role="status"]')?.textContent).toContain('This graph is not available');
    expect(mounted.host.textContent).not.toContain(REFUSED);
    expect(mounted.host.textContent).not.toContain('Recount');
    expect(mounted.host.querySelectorAll('[role="tab"]')).toHaveLength(0);
    const back = [...mounted.host.querySelectorAll('button')].find((button) => button.textContent === 'All graphs');
    back?.click();
    expect(nav.push).toHaveBeenCalled();
  });

  it('opens Instances on Explore, and Details', async () => {
    nav.query = `graph=${encodeURIComponent(SALES)}&view=individuals`;
    mounted = await mount(PlatformKnowledgeGraph, {});
    expect(mounted.host.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toBe('Instances');
    // The graph's views shown (Timeline waits for #2028), then the database's.
    expect([...mounted.host.querySelectorAll('[aria-label="Network modes"] [role="tab"]')].map((tab) => tab.textContent)).toEqual([
      'Explore',
      'Clusters',
      'Paths',
      'Table',
      'Gallery',
    ]);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(reads.some((r) => r.endpoint === 'admin/explorer/network' && (r.body.graph_uris as string[])[0] === SALES)).toBe(true);
    expect(mounted.host.querySelector('[data-instances-table]')).toBeNull();
    await mounted.unmount();

    reads.length = 0;
    nav.query = `graph=${encodeURIComponent(SALES)}&view=details`;
    mounted = await mount(PlatformKnowledgeGraph, {});
    expect(mounted.host.querySelector('[role="tab"][aria-selected="true"]')?.textContent).toBe('Details');
    expect(mounted.host.textContent).toContain('Label coverage');
    expect(reads.some((r) => r.endpoint.endsWith('network'))).toBe(false);
  });
});
