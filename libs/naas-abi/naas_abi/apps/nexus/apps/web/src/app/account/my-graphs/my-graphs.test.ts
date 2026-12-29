// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const NEXUS = 'http://ontology.naas.ai/nexus/';
const ME = `${NEXUS}person/alice`;
const ROLE = `${NEXUS}workspace-role/sales/alice`;
const SALES = `${NEXUS}workspace/sales`;
const PERMISSION = 'http://ontology.naas.ai/abi/permission/nexus/GetFile';
const card = (uri: string, label: string, kind: string) => ({ uri, label, class_uri: NEXUS + kind, class_label: kind });
const link = (source: string, target: string, label: string) => ({ source, target, predicate: NEXUS + label, label });

const OPENING = {
  uri: ME,
  graph_uris: ['urn:access', 'urn:contents'],
  items: [card(ME, 'Alice', 'Person'), card(ROLE, 'Alice — member of Sales', 'WorkspaceMemberRole'), card(SALES, 'Sales', 'Workspace')],
  relations: [link(ROLE, ME, 'inheresIn'), link(ROLE, SALES, 'roleIn')],
  truncated: false,
};
const world = vi.hoisted(() => ({
  reads: [] as { endpoint: string; body: Record<string, unknown> }[],
  usage: [] as string[],
  opening: null as unknown,
  paths: null as unknown,
  view: null as unknown,
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/account/my-graphs',
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('@/stores/auth', () => ({
  useAuthStore: (select: (state: unknown) => unknown) => select({ user: null, view: world.view }),
  authFetch: async (url: string) => {
    world.usage.push(url);
    const event = {
      id: 'e1', event_type: 'x', kind: '', label: 'Uploaded a file', service: 'nexus', category: 'activity',
      outcome: 'success', timestamp: '2026-12-20T14:00:00Z', workspace_id: null, workspace_name: null, page_path: null,
    };
    return Response.json({ timezone: 'UTC', feed: { total: 12, events: [event] } });
  },
}));
vi.mock('@/hooks/use-class-buckets', async () => {
  const { BFO_BUCKET_DEFS } = await import('@/lib/bfo-buckets');
  return { useClassBuckets: () => ({ bucketOf: () => BFO_BUCKET_DEFS[0], dictionary: [], loading: false }) };
});
vi.mock('@/hooks/use-graph-request', () => ({
  readGraph: async (endpoint: string, payload: string) => {
    world.reads.push({ endpoint, body: JSON.parse(payload) });
    if (endpoint.endsWith('/paths')) return world.paths;
    if (endpoint.endsWith('/instances')) return { items: [card(PERMISSION, 'Read a file', 'Permission')] };
    return { distribution: [], items: [], relations: [], total: 0, has_more: false };
  },
  useGraphRequest: (endpoint: string, body: Record<string, unknown>) => {
    world.reads.push({ endpoint, body });
    const data = endpoint.endsWith('/opening') ? world.opening : { graphs: [], selected_graphs: [], classes: [] };
    return { data, error: null, loading: false, retry: () => undefined };
  },
}));
vi.mock('@/components/graph/instance-inspector', () => ({ InstanceInspector: () => null }));
type CanvasProps = { nodes: { id: string; label: string }[]; edges: unknown[]; focusId: string | null; way?: string[]; onSelect: (id: string) => void };
vi.mock('@/components/graph/explorer/graph-flow-canvas', () => ({
  GraphFlowCanvas: ({ nodes, edges, focusId, way = [], onSelect }: CanvasProps) =>
    createElement(
      'div',
      { 'data-canvas': '', 'data-focus': focusId ?? '', 'data-edges': edges.length, 'data-way': way.join(' ') },
      nodes.map((node) => createElement('button', { key: node.id, 'data-card': node.id, onClick: () => onSelect(node.id) }, node.label)),
    ),
}));

const { default: Page } = await import('./page');

let mounted: Mounted | null = null;
const show = async () => (mounted = await mount(Page, {}));
const cards = () => [...mounted!.host.querySelectorAll('[data-card]')].map((node) => node.textContent);
const cardOf = (uri: string) => mounted!.host.querySelector(`[data-card="${uri}"]`);

beforeEach(() => {
  world.opening = OPENING;
  world.view = null;
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  world.reads.length = 0;
  world.usage.length = 0;
});

describe('Account › My graphs', () => {
  it('opens on the person in the middle of what surrounds them', async () => {
    await show();
    expect(mounted!.host.querySelector('h2')?.textContent).toBe('My graphs');
    // Their role without their name, which every role would start with.
    expect(cards()).toEqual(['Alice', 'member of Sales', 'Sales']);
    expect(mounted!.host.querySelector('[data-canvas]')?.getAttribute('data-focus')).toBe(ME);
    expect(world.reads.every((read) => read.endpoint.startsWith('me/explorer/'))).toBe(true);
    // Nothing of what they did is read before they are selected.
    expect(world.usage).toEqual([]);
  });

  it('shows recent activity on the person alone, with the way to Usage', async () => {
    const page = await show();
    await page.click(cardOf(SALES));
    expect(page.host.textContent).not.toContain('Recent activity');
    await page.click(cardOf(ME));
    await page.waitFor(() => expect(page.host.textContent).toContain('Uploaded a file'));
    expect(page.host.querySelector('a[href="/account/usage"]')?.textContent).toBe('See all in Usage');
    expect(new URL(world.usage[0]).searchParams.get('limit')).toBe('5');
    // The person stays: everything else hangs from them.
    expect([...page.host.querySelectorAll('button')].some((button) => button.textContent?.trim() === 'Hide')).toBe(false);
  });

  it('draws what the search finds with the way to it, over every graph', async () => {
    world.paths = {
      paths: [{ nodes: [ME, ROLE, PERMISSION], hops: [[link(ROLE, ME, 'inheresIn')], [link(ROLE, PERMISSION, 'grantsPermission')]] }],
      individuals: [OPENING.items[0], OPENING.items[1], card(PERMISSION, 'Read a file', 'Permission')],
      hubs: [], hub_count: 0, limits: [],
    };
    const page = await show();
    await page.type(page.host.querySelector('input'), 'read a');
    await page.waitFor(() => expect(page.host.querySelector('[role="option"]')).toBeTruthy());
    await page.click(page.host.querySelector('[role="option"]'));
    await page.waitFor(() => expect(cards()).toContain('Read a file'));
    expect(mounted!.host.querySelector('[data-canvas]')?.getAttribute('data-edges')).toBe('3');
    expect(mounted!.host.querySelector('[data-canvas]')?.getAttribute('data-way')).toBe([PERMISSION, ROLE, ME].join(' '));
    const asked = world.reads.find((read) => read.endpoint === 'me/explorer/paths')?.body;
    expect(asked).toMatchObject({ source_uri: ME, target_uri: PERMISSION, hub_limit: 0, graph_uris: OPENING.graph_uris });
  });

  it('draws nothing the person is not linked to', async () => {
    world.paths = { paths: [], individuals: [], hubs: [], hub_count: 0, limits: [] };
    const page = await show();
    await page.type(page.host.querySelector('input'), 'read a');
    await page.waitFor(() => expect(page.host.querySelector('[role="option"]')).toBeTruthy());
    await page.click(page.host.querySelector('[role="option"]'));
    await page.waitFor(() => expect(page.host.textContent).toContain('Could not find how this instance is linked to you.'));
    expect(cards()).not.toContain('Read a file');
  });

  it('says when some cards are left out, and when the graph is not written yet', async () => {
    world.opening = { ...OPENING, truncated: true };
    await show();
    expect(mounted!.host.textContent).toContain('Only the closest cards are drawn');
    await mounted!.unmount();
    world.opening = { ...OPENING, graph_uris: [], items: [], relations: [] };
    await show();
    expect(mounted!.host.textContent).toContain('Your graph is being prepared');
  });

  it('stays private in a view as the person, asking the server for nothing', async () => {
    world.view = { person: { name: 'Alice' } };
    await show();
    expect(mounted!.host.textContent).toContain('Private to Alice');
    expect(world.reads).toEqual([]);
  });
});
