// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { ExplorerOverview } from '@/lib/graph-explorer';
import { BFO_BUCKET_DEFS } from '@/lib/bfo-buckets';

const reads = vi.hoisted(() => [] as { endpoint: string; body: Record<string, unknown> }[]);
vi.mock('@/hooks/use-graph-request', () => ({
  readGraph: async (endpoint: string, payload: string) => {
    reads.push({ endpoint, body: JSON.parse(payload) });
    return {
      items: [{ uri: 'urn:acme', graph_uri: 'urn:g', label: 'Acme', class_uri: 'urn:Company', class_label: 'Company' }],
      has_more: false,
    };
  },
}));

const { GraphKnowledgeComposition } = await import('./graph-knowledge-composition');

const OVERVIEW = {
  graphs: [],
  selected_graphs: ['urn:g'],
  kpis: { instances: 3, named_individuals: 0, triples: 9, classes: 1, predicates: 1, relations: 2, literal_values: 0, labeled_instances: 3 },
  graph_metrics: [],
  classes: [{ uri: 'urn:Company', label: 'Company', count: 3, parents: [] }],
  relation_types: [{ uri: 'urn:owns', label: 'owns', count: 2 }],
} as unknown as ExplorerOverview;
const MATERIAL = BFO_BUCKET_DEFS.find((bucket) => bucket.type === 'Material Entity')!;

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  reads.length = 0;
});

async function setup() {
  const calls = { openClass: vi.fn(), openBucket: vi.fn(), openNetwork: vi.fn(), openIndividual: vi.fn(), exploreIndividuals: vi.fn() };
  mounted = await mount(GraphKnowledgeComposition, {
    target: { scope: 'workspace', workspaceId: 'ws' },
    graphUri: 'urn:g',
    overview: OVERVIEW,
    labels: new Map([['urn:Company', 'Company']]),
    bucketOf: () => MATERIAL,
    onOpenBucket: calls.openBucket,
    onOpenClass: calls.openClass,
    onOpenClusters: () => undefined,
    onOpenIndividuals: () => undefined,
    onOpenNetwork: calls.openNetwork,
    onOpenIndividual: calls.openIndividual,
    onExploreIndividuals: calls.exploreIndividuals,
  });
  return calls;
}
const bar = (label: string) =>
  [...document.querySelectorAll<HTMLButtonElement>('.ontology-bfo-bucket-row-button')].find((button) => button.getAttribute('aria-label')?.startsWith(label)) ?? null;
const dialog = () => document.querySelector('[data-composition-detail]');
const button = (text: string) => [...document.querySelectorAll('button')].find((item) => item.textContent?.trim() === text) ?? null;

describe('Explore seeds', () => {
  it('reads several individuals picked together, one individual, a class or the graph', async () => {
    const { exploreSeed } = await import('./graph-explore-mode');
    expect(exploreSeed('focus=urn%3Aa&focus=urn%3Ab')).toBe('individuals:urn:a urn:b');
    expect(exploreSeed('focus=urn%3Aa')).toBe('individual:urn:a');
    expect(exploreSeed('seedClass=urn%3AC')).toBe('class:urn:C');
    expect(exploreSeed('')).toBe('graph');
    // Its first import compiles the whole Explore mode: slow while other suites compile too.
  }, 30_000);
});

describe('Composition › a bar opens its individuals', () => {
  it('lists a class in a dialog and opens Explore seeded with it', async () => {
    const calls = await setup();
    await mounted!.click(bar('Company:'));
    await mounted!.flush();
    expect(dialog()?.textContent).toContain('Acme');
    expect(reads.at(-1)).toMatchObject({ endpoint: 'explorer/instances', body: { workspace_id: 'ws', graph_uris: ['urn:g'], class_uris: ['urn:Company'] } });
    expect(calls.openClass).not.toHaveBeenCalled();
    await mounted!.click(button('Explore in the graph'));
    expect(calls.openClass).toHaveBeenCalledWith('urn:Company');
    expect(dialog()).toBeNull();
  });

  it('reads a bucket through its classes; an individual opens Explore centred on it, its arrow its page', async () => {
    const calls = await setup();
    await mounted!.click(bar('Material Entity'));
    await mounted!.flush();
    expect(reads.at(-1)?.body.class_uris).toEqual(['urn:Company']);
    await mounted!.click(document.querySelector('[data-composition-detail] .ontology-bfo-bucket-detail-row'));
    expect(calls.exploreIndividuals).toHaveBeenCalledWith(['urn:acme']);
    expect(calls.openIndividual).not.toHaveBeenCalled();
    expect(calls.openBucket).not.toHaveBeenCalled();
    await mounted!.click(bar('Material Entity'));
    await mounted!.flush();
    await mounted!.click(document.querySelector('[aria-label="Open the page of Acme"]'));
    expect(calls.openIndividual).toHaveBeenCalledWith('urn:acme');
  });

  it('searches the individuals on the server from the top of the dialog', async () => {
    await setup();
    await mounted!.click(bar('Company:'));
    await mounted!.flush();
    await mounted!.type(document.querySelector('[data-composition-detail] input[type="search"]'), 'acm');
    await new Promise((resolve) => setTimeout(resolve, 350));
    await mounted!.flush();
    expect(reads.at(-1)?.body).toMatchObject({ search: 'acm', offset: 0, class_uris: ['urn:Company'] });
  });

  it('explores the individuals picked together', async () => {
    const calls = await setup();
    await mounted!.click(bar('Company:'));
    await mounted!.flush();
    expect(button('Explore 1 selected')).toBeNull();
    await mounted!.click(document.querySelector('[aria-label="Select Acme"]'));
    await mounted!.click(button('Explore 1 selected'));
    expect(calls.exploreIndividuals).toHaveBeenCalledWith(['urn:acme']);
  });

  it('reads a relationship by its predicate', async () => {
    const calls = await setup();
    await mounted!.click(bar('owns:'));
    await mounted!.flush();
    expect(reads.at(-1)?.body).toMatchObject({ class_uris: [], predicate: 'urn:owns' });
    await mounted!.click(button('Open in Graphs'));
    expect(calls.openNetwork).toHaveBeenCalled();
  });
});
