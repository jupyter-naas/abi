// @vitest-environment jsdom
import { testText } from '@/i18n/testing';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ExplorerGraphMetrics, ExplorerOverview } from '@/lib/graph-explorer';
import type { ApiDiscoveryInstance } from '../individuals-table';
import { createFormatter } from 'next-intl';

const english = testText();
const format = createFormatter({ locale: 'en' });

vi.mock('next/link', async () => (await import('@/lib/testing/next-link-mock')).nextLinkMock());

/** The instance reads: what was asked, and what the server answers (`respond`). */
const server = vi.hoisted(() => ({
  reads: [] as { endpoint: string; body: Record<string, unknown> }[],
  respond: (() => ({ data: null, error: null, loading: true })) as (body: Record<string, unknown>) => {
    data: unknown;
    error: string | null;
    loading: boolean;
  },
  retry: () => undefined as void,
}));
vi.mock('@/hooks/use-graph-request', () => ({
  readGraph: async (endpoint: string, payload: string) => {
    const body = JSON.parse(payload) as Record<string, unknown>;
    server.reads.push({ endpoint, body });
    return server.respond(body).data ?? { items: [], has_more: false };
  },
  useGraphRequest: (endpoint: string, body: Record<string, unknown>, enabled = true) => {
    if (enabled) server.reads.push({ endpoint, body });
    return { ...server.respond(body), retry: server.retry, refresh: () => undefined };
  },
}));

const { ClassInstances, GraphDetail, KnowledgeGraphList, graphKpis } = await import('./knowledge-graph-page');
type KnowledgeGraphListProps = Parameters<typeof KnowledgeGraphList>[0];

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
  server.reads.length = 0;
  server.respond = () => ({ data: null, error: null, loading: true });
  document.body.innerHTML = '';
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
  it('is a page header with the graphs counted, a New graph button, then the figures of the graphs listed', async () => {
    const onNewGraph = vi.fn();
    mounted = await mount(KnowledgeGraphList, listProps({ onNewGraph }));
    expect(mounted.host.querySelector('h2')?.textContent).toBe('Knowledge graph');
    expect(text(mounted)).toContain('3 graphs');
    // The list's figures, under the header: not one graph's (no coverage, no breakdown).
    const kpis = mounted.host.querySelector('[data-testid="graphs-kpis"]');
    for (const kpi of ['Graphs', 'Classes', 'Instances', 'Triples']) expect(kpis?.textContent).toContain(kpi);
    expect(kpis?.textContent).not.toContain('Writable');
    for (const kpi of ['Label coverage', 'Breakdown']) expect(text(mounted)).not.toContain(kpi);
    const button = [...mounted.host.querySelectorAll('button')].find((b) => b.textContent?.includes('New graph'));
    await mounted.click(button ?? null);
    expect(onNewGraph).toHaveBeenCalled();
  });

  it('shows the graphs as data cards in the gallery, a card opening its graph', async () => {
    const onOpen = vi.fn();
    mounted = await mount(KnowledgeGraphList, listProps({ onOpen }));
    const cards = [...mounted.host.querySelectorAll<HTMLElement>('.data-card[data-graph]')];
    expect(cards.map((c) => c.querySelector('.data-card-title')?.textContent)).toEqual(['Leads', 'Sales', 'Schema']);
    expect(cards[1].textContent).toMatch(/Triples\s*1,200/);
    expect(cards[1].textContent).toMatch(/Instances\s*12/);
    expect(cards[1].textContent).toMatch(/Classes\s*4/);
    expect(cards[1].textContent).toContain('data');
    await mounted.click(cards[1]);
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

  it('explains each figure instead of showing when the counts were computed', async () => {
    const computedAt = new Date(Date.now() - 4 * 60_000).toISOString();
    mounted = await mount(KnowledgeGraphList, listProps({ overview: overview(METRICS, { computed_at: computedAt, pending: [] }) }));
    const kpis = mounted.host.querySelector('[data-testid="graphs-kpis"]');
    expect(kpis?.textContent).toContain('Named graphs in this view');
    expect(kpis?.textContent).toContain('Subject, predicate, object statements');
    expect(kpis?.textContent).toContain('Unique subjects typed owl:NamedIndividual');
    expect(kpis?.textContent).toContain('Unique rdf:type other than owl:NamedIndividual');
    expect(kpis?.textContent).not.toContain('min ago');
    expect(mounted.host.querySelector('[data-testid="graphs-computed-at"]')).toBeNull();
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
    expect(mounted.host.querySelectorAll('.data-card[data-graph]')).toHaveLength(3);
    expect(mounted.host.querySelector('[data-testid="graphs-kpis"]')?.textContent).toContain('Classes');
    expect(mounted.host.querySelector('[data-testid="graphs-kpis"]')?.textContent).not.toContain('Writable');
  });

  it("lists the instances of the graphs shown when no filter narrows them", async () => {
    const props = listProps({ target: { scope: 'platform' }, tab: 'instances', onTab: vi.fn() });
    mounted = await mount(KnowledgeGraphList, props);
    expect(server.reads.at(-1)?.body.graph_uris).toEqual(METRICS.map((metric) => metric.uri));
    await mounted.unmount();
    mounted = await mount(KnowledgeGraphList, { ...props, filters: [METRICS[1].uri] });
    expect(server.reads.at(-1)?.body.graph_uris).toEqual([METRICS[1].uri]);
  });
});

describe('graphKpis', () => {
  it('reads the instances, triples and label coverage, then the breakdown', () => {
    const { summary, breakdown } = graphKpis(overview(METRICS.slice(0, 1)), format);
    expect(summary.map((k) => [english(k.label), k.value])).toEqual([
      ['Instances', '90'],
      ['Triples', '1,200'],
      ['Label coverage', '90%'],
    ]);
    expect(english(summary[2].note)).toBe('81 labeled · 9 missing');
    expect(breakdown.map((k) => english(k.label))).toEqual([
      'Classes',
      'Named instances',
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
    const { summary } = graphKpis(counting, format);
    expect(summary[0].value).toBe('—');
    expect(english(summary[0].note)).toBe('Counting…');
    expect(summary[2].value).toBe('—');
  });
});

describe('GraphDetail', () => {
  const props = (overrides: Partial<Parameters<typeof GraphDetail>[0]> = {}) => ({
    title: 'Sales',
    description: 'https://ontology.example.org/graph/sales',
    onBack: vi.fn(),
    overview: overview(METRICS.slice(0, 1)),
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
    for (const label of ['Instances', 'Triples', 'Label coverage', 'Classes', 'Named instances', 'Predicates', 'Relationships', 'Literal values'])
      expect(text(mounted)).toContain(label);
    expect(text(mounted)).toContain('1,200');
    expect(text(mounted)).not.toContain('Named graphs');
  });

  it('has no tabs: the header, the KPIs, then the instances (Network and Details are gone, #1799)', async () => {
    mounted = await mount(GraphDetail, props({ children: 'the instances' }));
    expect(mounted.host.querySelectorAll('[role="tab"]')).toHaveLength(0);
    expect(mounted.host.querySelector('[role="tabpanel"]')).toBeNull();
    for (const gone of ['Network', 'Details']) expect(text(mounted)).not.toContain(gone);
    expect(mounted.host.lastElementChild?.lastChild?.textContent).toBe('the instances');
  });

  it('shows no KPIs when the instances span several graphs', async () => {
    mounted = await mount(GraphDetail, props({ overview: null, title: 'All graphs' }));
    expect(text(mounted)).not.toContain('Label coverage');
    expect(mounted.host.querySelectorAll('.graph-kpis')).toHaveLength(0);
  });
});

// ── The instances ────────────────────────────────────────────────────────────

const SALES = 'https://ontology.example.org/graph/sales';
const LEADS = 'https://ontology.example.org/graph/leads';
const PERSON = 'https://ontology.example.org/Person';
const person = (n: number, graph = SALES): ApiDiscoveryInstance => ({
  uri: `https://ontology.example.org/id/person-${n}`,
  graph_uri: graph,
  label: `Person ${String(n).padStart(3, '0')}`,
  class_uri: PERSON,
  class_label: 'Person',
  properties: {},
  domain_relations_count: n,
  range_relations_count: 0,
  properties_count: 1,
});

/** A server of `total` instances, paged by offset and limit, searched by label. */
function serve(total: number, graph = SALES) {
  const all = Array.from({ length: total }, (_, i) => person(i + 1, i % 2 && graph !== SALES ? LEADS : graph));
  server.respond = (body) => {
    const search = String(body.search ?? '').toLowerCase();
    const kept = all.filter((p) => p.label.toLowerCase().includes(search));
    const offset = Number(body.offset);
    const limit = Number(body.limit);
    return { data: { items: kept.slice(offset, offset + limit), has_more: kept.length > offset + limit }, error: null, loading: false };
  };
}

const lastRead = () => server.reads[server.reads.length - 1];
const q = (selector: string) => mounted!.host.querySelector<HTMLElement>(selector);

describe('ClassInstances', () => {
  const props = (overrides: Partial<Parameters<typeof ClassInstances>[0]> = {}): Parameters<typeof ClassInstances>[0] => ({
    target: { scope: 'workspace', workspaceId: 'ws-1' },
    graphs: [SALES],
    classes: [PERSON],
    catalog: [
      { id: 'sales', uri: SALES, label: 'Sales', role_label: 'data' },
      { id: 'leads', uri: LEADS, label: 'Leads', role_label: 'data' },
    ],
    allClasses: [{ uri: PERSON, label: 'Person', count: 120, parents: [] }] as ExplorerOverview['classes'],
    onBack: vi.fn(),
    onOpen: vi.fn(),
    ...overrides,
  });

  it('is the header, then the table with its bar: no second title', async () => {
    serve(120);
    mounted = await mount(ClassInstances, props());
    await mounted.flush();
    expect(q('h2')?.textContent).toBe('Person');
    expect(text(mounted)).toContain('120 instances');
    expect(q('[data-action="open-class"]')?.getAttribute('href')).toContain('/workspace/ws-1/ontology');
    expect(lastRead().body).toEqual({ workspace_id: 'ws-1', graph_uris: [SALES], class_uris: [PERSON], search: '', offset: 0, limit: 50 });
    expect(mounted.host.querySelectorAll('h3')).toHaveLength(0);
    expect([...mounted.host.querySelectorAll('thead th')].map((th) => th.textContent)).not.toContain('Graph');
    expect(text(mounted)).toContain('Person 050');
    expect(text(mounted)).not.toContain('Person 051');
  });

  it('searches every instance, not only the ones loaded', async () => {
    serve(120);
    mounted = await mount(ClassInstances, props());
    await mounted.flush();
    const field = q('[data-view-bar] input') as HTMLInputElement;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(field, 'person 7');
    field.dispatchEvent(new Event('input', { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 300));
    await mounted.flush();
    expect(lastRead().body).toMatchObject({ search: 'person 7', offset: 0 });
  });

  it('does not look clickable where an instance has no page', async () => {
    serve(3);
    mounted = await mount(ClassInstances, props({ onOpen: undefined }));
    await mounted.flush();
    expect(q('tbody tr')?.hasAttribute('tabindex')).toBe(false);
    expect(q('tbody tr')?.className).not.toContain('cursor-pointer');
  });

  it('shows more, and opens an instance on its page', async () => {
    serve(70, LEADS);
    const onOpen = vi.fn();
    mounted = await mount(ClassInstances, props({ graphs: [SALES, LEADS], onOpen }));
    await mounted.flush();
    await mounted.click(q('.ontology-dashboard-more'));
    await mounted.flush();
    expect(lastRead().body.offset).toBe(50);
    expect(text(mounted)).toContain('Person 070');
    await mounted.click(q('tbody tr'));
    expect(onOpen).toHaveBeenCalledWith('https://ontology.example.org/id/person-1', LEADS);
  });
});
