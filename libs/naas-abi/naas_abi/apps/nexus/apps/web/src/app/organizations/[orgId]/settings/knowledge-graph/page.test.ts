// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ExplorerOverview } from '@/lib/graph-explorer';

const PATH = '/organizations/org-1/settings/knowledge-graph';
const nav = vi.hoisted(() => ({ query: '', push: vi.fn() }));
const reads = vi.hoisted(() => [] as { endpoint: string; body: Record<string, unknown> }[]);

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: nav.push }),
  useParams: () => ({ orgId: 'org-1' }),
  usePathname: () => PATH,
  useSearchParams: () => new URLSearchParams(nav.query),
}));

const ACME = 'http://ontology.naas.ai/graph/platform/organization/org-1';
const KPIS = {
  instances: 90, named_individuals: 12, triples: 1200, classes: 4, predicates: 9,
  relations: 300, literal_values: 500, labeled_instances: 81,
};
const GRAPH = { id: 'acme', uri: ACME, label: 'Acme', role_label: 'platform', can_write: false };
const OVERVIEW: ExplorerOverview = {
  graphs: [GRAPH],
  selected_graphs: [ACME],
  kpis: KPIS,
  graph_metrics: [{ ...GRAPH, ...KPIS }],
  classes: [],
};

vi.mock('@/hooks/use-graph-request', () => ({
  readGraph: async (endpoint: string, payload: string) => {
    reads.push({ endpoint, body: JSON.parse(payload) });
    return { items: [], neighbors: [], relations: [], has_more: false };
  },
  useGraphRequest: (endpoint: string, body: Record<string, unknown>, enabled = true) => {
    if (enabled) reads.push({ endpoint, body });
    const data = !enabled ? null : endpoint.endsWith('overview') ? OVERVIEW : endpoint.endsWith('catalog') ? { graphs: [GRAPH], selected_graphs: [], classes: [] } : null;
    return { data, error: null, loading: false, retry: () => undefined, refresh: () => undefined };
  },
}));
vi.mock('@/components/graph/instance-inspector', () => ({ InstanceInspector: () => null }));
vi.mock('@/components/graph/explorer/graph-flow-canvas', () => ({ GraphFlowCanvas: () => null }));

const { default: Page } = await import('./page');

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  nav.query = '';
  reads.length = 0;
});

describe('Organization Settings › Knowledge graph', () => {
  it("lists the organization's graph through its own routes, read only", async () => {
    mounted = await mount(Page, {});
    const page = mounted.host.querySelector('.knowledge-graph-page');
    expect(page?.getAttribute('data-scope')).toBe('organization');
    expect(page?.textContent).toContain('What this organization is made of');
    expect(mounted.host.querySelectorAll('.data-card[data-graph]')).toHaveLength(1);
    expect(reads.length).toBeGreaterThan(0);
    expect(reads.every((read) => read.endpoint.startsWith('organizations/org-1/explorer/'))).toBe(true);
    for (const change of ['New graph', 'Browse and edit']) expect(mounted.host.textContent).not.toContain(change);
  });

  it('opens it on its own page, with nothing to change', async () => {
    mounted = await mount(Page, {});
    await mounted.click(mounted.host.querySelector('.data-card[data-graph]'));
    const target = nav.push.mock.calls[0][0] as string;
    expect(target.startsWith(`${PATH}?`)).toBe(true);
    await mounted.unmount();
    nav.query = target.split('?')[1];
    mounted = await mount(Page, {});
    expect(mounted.host.querySelector('h2')?.textContent).toBe('Acme');
    expect(mounted.host.textContent).not.toMatch(/Delete|Clear|Import/);
  });
});
