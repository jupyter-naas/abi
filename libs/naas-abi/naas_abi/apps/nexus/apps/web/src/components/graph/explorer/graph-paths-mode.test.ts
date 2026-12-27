// @vitest-environment jsdom
import { createElement, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { BFO_BUCKET_DEFS } from '@/lib/bfo-buckets';
import { emptyExploration, type ExplorationState } from '@/lib/graph-exploration';
import { emptyPathsOptions, type PathsAnswer, type PathsOptions } from '@/lib/graph-paths';

const reads = vi.hoisted(() => [] as { endpoint: string; body: Record<string, unknown>; force: boolean }[]);
const served = vi.hoisted(() => ({ answer: null as unknown }));
vi.mock('@/hooks/use-graph-request', () => ({
  readGraph: async (endpoint: string, payload: string, _signal: AbortSignal, force = false) => {
    reads.push({ endpoint, body: JSON.parse(payload), force });
    if (endpoint.endsWith('/paths')) return served.answer;
    return { items: [{ uri: 'urn:bob', label: 'Bob', class_uri: 'urn:Person', class_label: 'Person' }] };
  },
}));
vi.mock('./graph-flow-canvas', () => ({
  GraphFlowCanvas: ({ nodes }: { nodes: { id: string; label: string }[] }) => createElement('div', { 'data-canvas': nodes.map((node) => node.label).join(',') }),
}));
vi.mock('../instance-inspector', () => ({ InstanceInspector: () => null }));

const { GraphPathsMode } = await import('./graph-paths-mode');

const ANSWER: PathsAnswer = {
  paths: [
    { nodes: ['urn:a', 'urn:z'], hops: [[{ source: 'urn:z', target: 'urn:a', predicate: 'urn:hired', label: 'hired', graph_uri: 'urn:g' }]] },
    {
      nodes: ['urn:a', 'urn:b', 'urn:z'],
      hops: [
        [{ source: 'urn:a', target: 'urn:b', predicate: 'urn:knows', label: 'knows', graph_uri: 'urn:g' }],
        [{ source: 'urn:b', target: 'urn:z', predicate: 'urn:owns', label: 'owns', graph_uri: 'urn:g' }],
      ],
    },
  ],
  individuals: [
    { uri: 'urn:a', label: 'Alice' },
    { uri: 'urn:b', label: 'Bob' },
    { uri: 'urn:z', label: 'Zed' },
  ],
  hubs: [],
  hub_count: 0,
  limits: [],
};
const NONE: PathsAnswer = { paths: [], individuals: [], hubs: [], hub_count: 0, limits: [] };
const ENDS: PathsOptions = { ...emptyPathsOptions(), source: { uri: 'urn:a', label: 'Alice' }, target: { uri: 'urn:z', label: 'Zed' } };
const target = { scope: 'workspace', workspaceId: 'ws' } as const;

let mounted: Mounted;
let latest: ExplorationState;
function Harness({ initial }: { initial: Partial<ExplorationState> }) {
  const [state, setState] = useState<ExplorationState>({ ...emptyExploration('urn:g'), ...initial });
  latest = state;
  return createElement(GraphPathsMode, {
    bar: (slots) => createElement('div', { 'data-bar': slots?.count ?? '' }),
    target,
    graphUri: 'urn:g',
    graphLabel: 'Sales',
    bucketOf: () => BFO_BUCKET_DEFS[0],
    relationTypes: [{ uri: 'urn:knows', label: 'knows' }],
    state,
    setState,
  });
}
const show = async (initial: Partial<ExplorationState> = {}) => {
  mounted = await mount(Harness, { initial });
};
const button = (name: string) => [...mounted.host.querySelectorAll('button')].find((item) => item.textContent === name) ?? null;
const searches = () => reads.filter((read) => read.endpoint === 'explorer/paths');

beforeEach(() => {
  reads.length = 0;
  served.answer = ANSWER;
});
afterEach(() => mounted.unmount());

describe('Paths', () => {
  it('waits for two instances, the one selected in Explore offered first', async () => {
    const alice = { id: 'urn:a', label: 'Alice', classUri: '', classLabel: '', graphUri: 'urn:g' };
    await show({ selected: 'urn:a', nodes: { 'urn:a': alice } });
    expect(mounted.host.querySelector('.graph-paths-picked')?.textContent).toBe('Alice');
    expect((button('Find paths') as HTMLButtonElement).disabled).toBe(true);
    vi.useFakeTimers();
    await mounted.type(mounted.host.querySelector('input[aria-label^="To"]'), 'bo');
    vi.advanceTimersByTime(300);
    vi.useRealTimers();
    await mounted.flush();
    await mounted.click(mounted.host.querySelector('[role="option"]'));
    expect((button('Find paths') as HTMLButtonElement).disabled).toBe(false);
    expect(searches()).toHaveLength(0);
  });

  it('searches from its button and lists each path with its triples and their way', async () => {
    await show({ paths: { draft: ENDS, asked: null } });
    await mounted.click(button('Find paths'));
    await mounted.flush();
    expect(searches()).toEqual([{ endpoint: 'explorer/paths', force: true, body: expect.objectContaining({ workspace_id: 'ws', graph_uris: ['urn:g'], source_uri: 'urn:a', target_uri: 'urn:z', max_depth: 3 }) }]);
    const rows = [...mounted.host.querySelectorAll('.graph-paths-row')];
    expect(rows.map((row) => row.textContent)).toEqual(['1 hopAlicehiredZed', '2 hopsAliceknowsBobownsZed']);
    expect(rows[0].querySelector('.graph-paths-triple svg')?.getAttribute('aria-label')).toBe('towards the previous');
    expect(mounted.host.textContent).toContain('Every relation comes from Sales.');
    expect(mounted.host.textContent).toContain('It does not mean that one instance causes');
    // Opening a path draws it alone, again draws them all.
    const canvas = () => mounted.host.querySelector('[data-canvas]')?.getAttribute('data-canvas');
    expect(canvas()?.split(',').sort()).toEqual(['Alice', 'Bob', 'Zed']);
    await mounted.click(rows[0]);
    expect(canvas()?.split(',').sort()).toEqual(['Alice', 'Zed']);
    await mounted.click(rows[0]);
    expect(canvas()?.split(',')).toHaveLength(3);
  });

  it('shows the last search again on the way back, without forcing a new read', async () => {
    await show({ paths: { draft: { ...ENDS, depth: 5 }, asked: ENDS } });
    await mounted.flush();
    expect(searches().map((read) => [read.force, read.body.max_depth])).toEqual([[false, 3]]);
    expect(mounted.host.querySelectorAll('.graph-paths-row')).toHaveLength(2);
  });

  it('tells no path from a search that did not read everything', async () => {
    served.answer = NONE;
    await show({ paths: { draft: ENDS, asked: ENDS } });
    await mounted.flush();
    expect(mounted.host.textContent).toContain('No path of 3 hops or fewer');
    await mounted.unmount();
    served.answer = { ...NONE, limits: ['timeout'], hub_count: 2, hubs: [{ uri: 'urn:fr', label: 'France' }] };
    await show({ paths: { draft: ENDS, asked: ENDS } });
    await mounted.flush();
    expect(mounted.host.textContent).toContain('one may exist');
    expect(mounted.host.querySelector('[role="status"].graph-workspace-notice')?.textContent).toContain('2 hubs of more than 200 links were not crossed, such as France.');
  });

  it('keeps the options with the exploration', async () => {
    await show({ paths: { draft: ENDS, asked: null } });
    await mounted.click(mounted.host.querySelector('[aria-label="Swap the two ends"]'));
    await mounted.click(button('5'));
    await mounted.click(button('Deselect all'));
    expect(latest.paths?.draft).toMatchObject({ source: { uri: 'urn:z' }, target: { uri: 'urn:a' }, depth: 5, relations: { only: true, uris: [] } });
    expect((button('Find paths') as HTMLButtonElement).disabled).toBe(true);
  });
});
