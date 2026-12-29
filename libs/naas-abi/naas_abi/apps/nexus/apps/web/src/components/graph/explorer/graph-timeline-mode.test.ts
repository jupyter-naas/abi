// @vitest-environment jsdom
import { createElement, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { BFO_BUCKET_DEFS, type BfoBucketDef } from '@/lib/bfo-buckets';
import { emptyExploration, type ExplorationState } from '@/lib/graph-exploration';
import type { ExplorerOverview } from '@/lib/graph-explorer';
import { emptyTimeline, type TimelineItem, type TimelineState } from '@/lib/graph-timeline';

const reads = vi.hoisted(() => [] as { endpoint: string; body: Record<string, unknown> }[]);
const served = vi.hoisted(() => ({ answer: (_endpoint: string, _body: Record<string, unknown>): unknown => ({}) }));
vi.mock('@/hooks/use-graph-request', () => ({
  readGraph: async (endpoint: string, payload: string) => {
    const body = JSON.parse(payload);
    reads.push({ endpoint, body });
    return served.answer(endpoint, body);
  },
}));
vi.mock('./graph-flow-canvas', () => ({
  GraphFlowCanvas: ({ nodes }: { nodes: { label: string; outline?: string }[] }) =>
    createElement('div', { 'data-canvas': nodes.map((node) => `${node.label}:${node.outline ?? 'in'}`).join(',') }),
}));
vi.mock('../instance-inspector', () => ({ InstanceInspector: () => null }));

const { GraphTimelineMode } = await import('./graph-timeline-mode');

const process = BFO_BUCKET_DEFS.find((item) => item.type === 'Process') as BfoBucketDef;
const entity = BFO_BUCKET_DEFS.find((item) => item.type === 'Material Entity') as BfoBucketDef;
const row = (label: string, more: Partial<TimelineItem> = {}): TimelineItem => ({
  uri: `urn:${label}`,
  label,
  class_uri: 'urn:Work',
  class_label: 'Work',
  status: null,
  start: null,
  end: null,
  contradictory: false,
  dates: [],
  date_count: 0,
  ...more,
});
const job = row('Job', {
  start: '2019-10-01',
  dates: [{ value: '2019-10-01', kind: 'start', property: 'urn:began', graph_uri: 'urn:g' }],
  date_count: 1,
});
const page = (items: TimelineItem[], next: number | null = null) => ({ items, next_offset: next, properties: { 'urn:began': 'has first instant' } });
const OVERVIEW = {
  classes: [
    { uri: 'urn:Work', label: 'Work', count: 3, parents: [] },
    { uri: 'urn:Person', label: 'Person', count: 2, parents: [] },
  ],
  temporal: {
    dated: { 'urn:Work': 1 },
    properties: [
      { property: 'urn:began', label: 'began', kind: 'start', class: 'urn:Work', count: 1, first: '2019-10-01', last: '2019-10-01' },
      { property: 'urn:created', label: 'created', kind: 'recorded', class: 'urn:Person', count: 2, first: '2026-01-01', last: '2026-01-01' },
    ],
  },
} as unknown as ExplorerOverview;

const TARGET = { scope: 'platform' as const };
let mounted: Mounted;
function Harness({ timeline, overview }: { timeline: Partial<TimelineState>; overview: ExplorerOverview | null }) {
  const [state, setState] = useState<ExplorationState>({ ...emptyExploration('urn:g'), timeline: { ...emptyTimeline(), ...timeline } });
  return createElement(GraphTimelineMode, {
    bar: (slots) => createElement('div', { 'data-bar': slots?.count ?? '' }),
    target: TARGET,
    graphUri: 'urn:g',
    graphLabel: 'Sales',
    bucketOf: (uri: string) => (uri === 'urn:Work' ? process : entity),
    overview,
    labels: new Map(),
    state,
    setState,
  });
}
const settle = () => act(async () => void (await new Promise((resolve) => setTimeout(resolve, 260))));
const show = async (timeline: Partial<TimelineState> = {}, overview: ExplorerOverview | null = OVERVIEW) => {
  mounted = await mount(Harness, { timeline, overview });
  await settle();
};
const groups = () => [...mounted.host.querySelectorAll('.graph-timeline-group')].map((group) => group.getAttribute('aria-label'));
const rows = () => [...mounted.host.querySelectorAll('.graph-timeline-name')].map((name) => name.textContent);
const click = async (label: string) => {
  const found = [...mounted.host.querySelectorAll('button')].find((button) => button.textContent === label);
  await act(async () => found?.click());
  await settle();
};

beforeEach(() => {
  reads.length = 0;
  served.answer = (_, body) => (body.undated ? page([row('Undated')]) : page([job]));
});
afterEach(() => mounted.unmount());

describe('Timeline', () => {
  it('lists the dated rows, then those without a date in their own group', async () => {
    await show();
    expect(reads.map((read) => read.endpoint)).toEqual(['admin/explorer/timeline', 'admin/explorer/timeline']);
    // Every class: the server is not told which. Undated: the classes a date could place only.
    expect(reads[0].body).toEqual({ graph_uris: ['urn:g'], limit: 100, offset: 0 });
    expect(reads[1].body).toMatchObject({ undated: true, class_uris: ['urn:Work'] });
    expect(groups()).toEqual(['Work', 'No known date']);
    expect(rows()).toEqual(['Job', 'Undated']);
    expect(mounted.host.querySelector('.graph-timeline-bar')?.className).toContain('is-open-end');
    expect(mounted.host.querySelector('.graph-timeline-row')?.textContent).toContain('Oct 1, 2019 – end not stated');
    expect(mounted.host.querySelector('[data-bar]')?.getAttribute('data-bar')).toBe('1 dated instance');
  });

  it('says which dates the graph carries, the recorded ones apart', async () => {
    await show();
    const sections = [...mounted.host.querySelectorAll('.graph-workspace-left section')].map((section) => section.textContent);
    expect(sections[1]).toContain('Work');
    expect(sections[1]).not.toContain('Person');
    expect(sections[2]).toBe('Process start and endhas first instant2019');
    expect(sections[3]).toContain('not when things happened');
    expect(sections[3]).toContain('created');
  });

  it('shows the recorded dates on demand only, for the rows without a date', async () => {
    const recorded = { value: '2026-01-01', kind: 'recorded' as const, property: 'urn:created', graph_uri: 'urn:g' };
    served.answer = (_, body) => (body.undated ? page([row('Undated', body.recorded ? { recorded } : {})]) : page([job]));
    await show();
    const box = () => mounted.host.querySelector<HTMLInputElement>('.graph-workspace-left input[type="checkbox"]');
    expect(box()?.closest('label')?.textContent).toBe('Show recorded dates');
    expect(box()?.checked).toBe(false);
    expect(reads.some((read) => 'recorded' in read.body)).toBe(false);
    expect(mounted.host.querySelector('.is-recorded')).toBeNull();

    await act(async () => box()?.click());
    await settle();
    expect(box()?.checked).toBe(true);
    // The people, only ever recorded, come with it; the dated rows are not asked again.
    expect(reads.slice(2).map((read) => read.body)).toEqual([expect.objectContaining({ undated: true, recorded: true, class_uris: ['urn:Work', 'urn:Person'] })]);
    expect(groups()).toEqual(['Work', 'No known date']);
    expect(mounted.host.querySelectorAll('.is-recorded')).toHaveLength(1);
    expect([...mounted.host.querySelectorAll('.graph-timeline-row')].at(-1)?.textContent).toContain('Recorded Jan 1, 2026');
  });

  it('cannot show recorded dates a graph does not carry', async () => {
    await show({}, { ...OVERVIEW, temporal: { ...OVERVIEW.temporal, properties: [] } } as unknown as ExplorerOverview);
    expect(mounted.host.querySelector<HTMLInputElement>('.graph-workspace-left input')?.disabled).toBe(true);
    expect(mounted.host.textContent).toContain('This graph carries none.');
  });

  it('keeps what a period cannot decide on out of what it holds', async () => {
    served.answer = (_, body) => (body.undated ? page([]) : page([{ ...job, status: 'in' }, { ...row('Doubt'), start: '2010', status: 'maybe', dates: job.dates }]));
    await show({ from: '2019-01-01', to: '2020-01-01' });
    expect(reads[0].body).toMatchObject({ from_date: '2019-01-01', to_date: '2020-01-01' });
    expect(groups()).toEqual(['Work', 'Not certain in this period']);
  });

  it('reads the next page after the first', async () => {
    served.answer = (_, body) => (body.undated ? page([]) : body.offset ? page([row('Older', { dates: job.dates })]) : page([job], 100));
    await show();
    await click('Load more');
    expect(reads.at(-1)?.body.offset).toBe(100);
    expect(rows()).toEqual(['Job', 'Older']);
  });

  it('asks nothing without a class, or for a period that ends before it starts', async () => {
    await show({ hidden: ['urn:Work'] });
    expect(reads).toEqual([]);
    expect(mounted.host.textContent).toContain('Select a class');
    await mounted.unmount();
    await show({ from: '2021-01-01', to: '2020-01-01' });
    expect(reads).toEqual([]);
    expect(mounted.host.textContent).toContain('starts before it ends');
  });

  it('says so when no date places anything, and when the dates were not counted', async () => {
    served.answer = () => page([]);
    await show({}, { ...OVERVIEW, temporal: null } as ExplorerOverview);
    expect(mounted.host.textContent).toContain('No instance of this graph carries a date');
    expect(mounted.host.textContent).toContain('were not counted yet');
  });

  it('draws the network at a date, without the neighbours that ended before', async () => {
    served.answer = (endpoint, body) => {
      if (endpoint.endsWith('/network'))
        return {
          items: [{ uri: 'urn:Job', label: 'Job', class_uri: 'urn:Work' }],
          neighbors: ['Alice', 'Old'].map((name) => ({ uri: `urn:${name}`, label: name, class_uri: 'urn:Person' })),
          relations: ['Alice', 'Old'].map((name) => ({ source: 'urn:Job', target: `urn:${name}`, predicate: 'urn:p', label: 'p' })),
        };
      return body.instance_uris ? page([row('Alice'), row('Old', { status: 'out' })]) : page([{ ...job, status: 'maybe' }]);
    };
    await show({ view: 'network', at: '2020-05-01' });
    expect(reads.map((read) => read.endpoint.split('/').at(-1))).toEqual(['timeline', 'network', 'timeline']);
    expect(reads[0].body).toMatchObject({ from_date: '2020-05-01', to_date: '2020-05-01' });
    expect(reads[1].body).toMatchObject({ instance_uris: ['urn:Job'] });
    expect(reads[2].body).toMatchObject({ instance_uris: ['urn:Alice', 'urn:Old'], from_date: '2020-05-01' });
    expect(mounted.host.querySelector('[data-canvas]')?.getAttribute('data-canvas')).toBe('Job:maybe,Alice:undated');
    expect(mounted.host.querySelector('.graph-workspace-notice')?.textContent).toContain('1 linked instance is left out');
  });
});
