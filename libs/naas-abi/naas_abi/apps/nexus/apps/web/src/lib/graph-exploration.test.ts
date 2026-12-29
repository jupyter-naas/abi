import { describe, expect, it } from 'vitest';
import { BFO_BUCKET_BY_TYPE } from './bfo-buckets';
import {
  separateBoxes,
  addToExploration,
  bucketByType,
  bucketDistribution,
  classShown,
  clusterGraph,
  collapseIndividual,
  emptyExploration,
  explorationFacets,
  forceLayout,
  forceLayout3d,
  hideIndividual,
  openExploration,
  radialLayout,
  resetFilters,
  seedExploration,
  seedFilters,
  toggleClassFilter,
  universeFrame,
  universeModel,
  visibleExploration, wayBetween, declutterLabels, packComponents } from './graph-exploration';
import type { ExplorerClass } from './graph-explorer';
import { testText } from '@/i18n/testing';

const text = testText();

const G = 'urn:graph';
const bucketOf = (uri: string) =>
  uri === 'urn:Person' || uri === 'urn:Firm' ? BFO_BUCKET_BY_TYPE['Material Entity'] : uri === 'urn:Mandate' ? BFO_BUCKET_BY_TYPE.Realizable : BFO_BUCKET_BY_TYPE.Unknown;
const person = (n: number) => ({ uri: `urn:p${n}`, label: `P${n}`, class_uri: 'urn:Person', class_label: 'Person' });
const rel = (s: string, t: string, p = 'urn:knows') => ({ source: s, target: t, predicate: p, label: p.slice(4) });

describe('exploration state', () => {
  it('opens a class or a category from Clusters on it alone; a new seed drops the last filters', () => {
    const firm = { uri: 'urn:f1', label: 'F1', class_uri: 'urn:Firm', class_label: 'Firm' };
    const mandate = { uri: 'urn:m1', label: 'M1', class_uri: 'urn:Mandate', class_label: 'Mandate' };
    const before = { ...emptyExploration(G), hiddenPredicates: ['urn:knows'], hiddenBuckets: ['Realizable'] };
    const seeded = seedExploration(before, 'class:urn:Person', [person(1), person(2)], [], [firm, mandate]);
    expect([seeded.hiddenPredicates, seeded.hiddenBuckets]).toEqual([[], []]);
    expect(seedFilters(seeded, 'class:urn:Person').hiddenClasses.sort()).toEqual(['urn:Firm', 'urn:Mandate']);
    // A category shows itself with its neighbours.
    expect(seedFilters(seeded, 'bucket:Material Entity')).toBe(seeded);
    expect(seedFilters(seeded, 'individual:urn:p1')).toBe(seeded);
    const reset = resetFilters({ ...seedFilters(seeded, 'class:urn:Person'), hidden: ['urn:p2'], hiddenPredicates: ['urn:x'] });
    expect([reset.hiddenBuckets, reset.hiddenClasses, reset.hiddenPredicates, reset.hidden]).toEqual([[], [], [], []]);
  });

  it('adds individuals and only the relations between drawn ones', () => {
    const state = addToExploration(emptyExploration(G), [person(1), person(2)], [rel('urn:p1', 'urn:p2'), rel('urn:p1', 'urn:out')]);
    expect(Object.keys(state.nodes)).toEqual(['urn:p1', 'urn:p2']);
    expect(Object.keys(state.edges)).toEqual(['urn:p1|urn:knows|urn:p2']);
    expect(state.nodes['urn:p1'].graphUri).toBe(G);
  });

  it('keeps to the subgraph budget and says what it left out', () => {
    const state = addToExploration(emptyExploration(G), [person(1), person(2), person(3)], [], { budget: 2 });
    expect(Object.keys(state.nodes)).toHaveLength(2);
    expect(text(state.notice!)).toMatch(/1 more instances were left out/);
  });

  it('marks the expanded individual and keeps what an individual already had', () => {
    let state = addToExploration(emptyExploration(G), [person(1)], []);
    state = addToExploration(state, [{ ...person(1), label: 'Other' }, person(2)], [rel('urn:p1', 'urn:p2')], { expanded: 'urn:p1' });
    expect(state.nodes['urn:p1']).toMatchObject({ label: 'P1', expanded: true });
  });

  it('opens on a person in the middle, and draws nothing that a filter cuts from them', () => {
    const firm = { uri: 'urn:f1', label: 'F1', class_uri: 'urn:Firm', class_label: 'Firm' };
    const mandate = { uri: 'urn:m1', label: 'M1', class_uri: 'urn:Mandate', class_label: 'Mandate' };
    const relations = [rel('urn:m1', 'urn:p1', 'urn:of'), rel('urn:m1', 'urn:f1', 'urn:at'), rel('urn:p2', 'urn:p1')];
    const opening = { uri: 'urn:p1', graph_uris: [G, 'urn:other'], items: [person(1), person(2), firm, mandate], relations, truncated: true };
    const state = openExploration(emptyExploration(G), 'opening:urn:p1', opening);
    expect([state.layout, state.focus, state.selected]).toEqual(['radial', 'urn:p1', null]);
    expect(text(state.notice!)).toMatch(/closest cards/);
    const drawn = (change: object) => visibleExploration({ ...state, ...change }, bucketOf).nodes.map((node) => node.id);
    expect(drawn({})).toEqual(['urn:p1', 'urn:p2', 'urn:f1', 'urn:m1']);
    // Without the mandate, the firm would stand alone.
    expect(drawn({ hiddenClasses: ['urn:Mandate'] })).toEqual(['urn:p1', 'urn:p2']);
    expect(drawn({ hiddenPredicates: ['urn:at'] })).toEqual(['urn:p1', 'urn:p2', 'urn:m1']);
    // The person stays, whatever is asked: the cards would stand alone.
    expect(drawn({ hiddenClasses: ['urn:Person'] })).toEqual(['urn:p1', 'urn:f1', 'urn:m1']);
    expect(hideIndividual(state, 'urn:p1')).toBe(state);
    expect(hideIndividual({ ...state, focus: 'urn:m1' }, 'urn:m1').focus).toBe('urn:p1');
    expect(wayBetween('urn:p1', 'urn:f1', relations)).toEqual(['urn:f1', 'urn:m1', 'urn:p1']);
    expect(wayBetween('urn:p1', 'urn:apart', relations)).toEqual([]);
  });

  it('seeds again from scratch', () => {
    let state = addToExploration(emptyExploration(G), [person(1)], []);
    state = hideIndividual(state, 'urn:p1');
    state = seedExploration(state, 'class:urn:Person', [person(2)], []);
    expect(Object.keys(state.nodes)).toEqual(['urn:p2']);
    expect(state.hidden).toEqual([]);
    expect(state.seed).toBe('class:urn:Person');
  });

  it('hides, filters by BFO category and predicate, and turns relations off', () => {
    let state = addToExploration(
      emptyExploration(G),
      [person(1), person(2), { uri: 'urn:m', class_uri: 'urn:Mandate' }],
      [rel('urn:p1', 'urn:p2'), rel('urn:p1', 'urn:m', 'urn:holds')],
    );
    expect(visibleExploration(state, bucketOf).edges).toHaveLength(2);
    state = { ...state, hiddenBuckets: ['Realizable'] };
    expect(visibleExploration(state, bucketOf).nodes.map((n) => n.id)).toEqual(['urn:p1', 'urn:p2']);
    state = { ...state, hiddenBuckets: [], hiddenPredicates: ['urn:knows'] };
    expect(visibleExploration(state, bucketOf).edges.map((e) => e.predicate)).toEqual(['urn:holds']);
    state = hideIndividual({ ...state, selected: 'urn:p2' }, 'urn:p2');
    expect(state.selected).toBeNull();
    expect(visibleExploration({ ...state, showRelations: false }, bucketOf).edges).toEqual([]);
    const facets = explorationFacets(state, bucketOf);
    expect(facets.buckets.map((b) => [b.bucket.type, b.count])).toEqual([['Material Entity', 2], ['Realizable', 1]]);
  });

  it('collapses the neighbours only the individual brought in', () => {
    let state = addToExploration(
      emptyExploration(G),
      [person(1), person(2), person(3), person(4)],
      [rel('urn:p1', 'urn:p2'), rel('urn:p1', 'urn:p3'), rel('urn:p3', 'urn:p4')],
      { expanded: 'urn:p1' },
    );
    state = { ...state, pinned: ['urn:p2'] };
    state = collapseIndividual(state, 'urn:p1');
    // p2 is pinned, p3 also links to p4: both stay.
    expect(Object.keys(state.nodes).sort()).toEqual(['urn:p1', 'urn:p2', 'urn:p3', 'urn:p4']);
    state = collapseIndividual({ ...state, pinned: [] }, 'urn:p1');
    expect(Object.keys(state.nodes).sort()).toEqual(['urn:p1', 'urn:p3', 'urn:p4']);
    expect(state.nodes['urn:p1'].expanded).toBe(false);
  });
});

describe('layouts', () => {
  it('lays out the same graph the same way, linked individuals closer', () => {
    const ids = ['a', 'b', 'c', 'd'];
    const links = [{ source: 'a', target: 'b' }];
    const one = forceLayout(ids, links);
    expect(forceLayout(ids, links)).toEqual(one);
    const dist = (p: string, q: string) => Math.hypot(one[p].x - one[q].x, one[p].y - one[q].y);
    expect(dist('a', 'b')).toBeLessThan(dist('c', 'd'));
    expect(forceLayout(ids, links, { fixed: { a: { x: 7, y: 9 } } }).a).toEqual({ x: 7, y: 9 });
  });

  it('puts the centre first, then rings by hops, the unreached outside', () => {
    const at = radialLayout(['a', 'b', 'c', 'z'], [{ source: 'a', target: 'b' }, { source: 'b', target: 'c' }], 'a');
    const r = (id: string) => Math.hypot(at[id].x, at[id].y);
    expect(at.a).toEqual({ x: 0, y: 0 });
    expect(r('b')).toBeLessThan(r('c'));
    expect(r('c')).toBeLessThan(r('z'));
  });
});

describe('overview and clusters', () => {
  const classes: ExplorerClass[] = [
    { uri: 'urn:Person', label: 'Person', count: 30, parents: [] },
    { uri: 'urn:Firm', label: 'Firm', count: 5, parents: [] },
    { uri: 'urn:Mandate', label: 'Mandate', count: 12, parents: [] },
    { uri: 'urn:Empty', label: 'Empty', count: 0, parents: [] },
  ];
  const links = [
    { source: 'urn:Person', target: 'urn:Firm', count: 40 },
    { source: 'urn:Firm', target: 'urn:Person', count: 2 },
    { source: 'urn:Person', target: 'urn:Mandate', count: 9 },
    { source: 'urn:Person', target: 'urn:Person', count: 3 },
  ];

  it('sums individuals by BFO category', () => {
    expect(bucketDistribution(classes, bucketOf).map((b) => [b.bucket.type, b.count, b.classes])).toEqual([
      ['Material Entity', 35, 2],
      ['Realizable', 12, 1],
    ]);
  });

  it('draws one super-node per class within the budget, links summed both ways', () => {
    const model = universeModel(classes, links, bucketOf, new Map([['urn:Firm', 'Member firm']]), 2);
    expect(model.nodes.map((n) => n.label)).toEqual(['Person', 'Mandate']);
    expect(model.leftOut).toBe(1);
    expect(model.links).toEqual([expect.objectContaining({ source: 'urn:Mandate', target: 'urn:Person', count: 9 })]);
    const all = universeModel(classes, links, bucketOf, new Map());
    expect(all.links.find((l) => l.count === 42)).toBeTruthy();
    expect(all.nodes[0].radius).toBeGreaterThan(all.nodes[2].radius);
    expect(universeModel(classes, null, bucketOf, new Map()).links).toEqual([]);
    const pos = forceLayout3d(all.nodes, all.links, 20);
    expect(Object.keys(pos).sort()).toEqual(['urn:Firm', 'urn:Mandate', 'urn:Person']);
  });

  it('groups classes by BFO category, links between groups, internal ones apart', () => {
    const { clusters, links: between } = clusterGraph(classes, links, bucketOf, new Map(), 'bucket', (bucket) => text(bucket.name));
    const material = clusters.find((c) => c.id === 'Material Entity')!;
    expect(material).toMatchObject({ count: 35, internal: 45, external: 9 });
    expect(material.classes.map((c) => c.uri)).toEqual(['urn:Person', 'urn:Firm']);
    expect(between).toEqual([{ source: 'Material Entity', target: 'Realizable', count: 9 }]);
    const inside = clusterGraph(classes, links, bucketOf, new Map(), 'class', (bucket) => text(bucket.name), 'Material Entity');
    expect(inside.clusters.map((c) => c.id)).toEqual(['urn:Person', 'urn:Firm']);
    expect(inside.links).toEqual([{ source: 'urn:Firm', target: 'urn:Person', count: 42 }]);
  });

  it('draws no class inside another and frames most of them', () => {
    const classes = [
      { uri: 'urn:a', label: 'A', count: 90000 },
      { uri: 'urn:b', label: 'B', count: 80000 },
      { uri: 'urn:c', label: 'C', count: 3 },
    ] as unknown as Parameters<typeof universeModel>[0];
    const links = [{ source: 'urn:a', target: 'urn:b', count: 500000 }];
    const model = universeModel(classes, links, () => BFO_BUCKET_BY_TYPE.Unknown, new Map(), 300);
    expect(Math.max(...model.nodes.map((node) => node.radius))).toBe(14);
    const positions = forceLayout3d(model.nodes, model.links);
    const [a, b] = [positions['urn:a'], positions['urn:b']];
    expect(Math.hypot(a.x - b.x, a.y - b.y, a.z - b.z)).toBeGreaterThanOrEqual(model.nodes[0].radius + model.nodes[1].radius);
    const frame = universeFrame(model.nodes, positions);
    expect(frame.reach).toBeGreaterThan(14);
  });

});

describe('Explore layouts keep cards readable', () => {
  it('moves apart the cards that overlap, and leaves the others', () => {
    const out = separateBoxes({ a: { x: 0, y: 0 }, b: { x: 20, y: 5 }, far: { x: 900, y: 900 } }, { width: 200, height: 66 });
    const apart = Math.abs(out.a.x - out.b.x) >= 199 || Math.abs(out.a.y - out.b.y) >= 65;
    expect(apart).toBe(true);
    expect(out.far).toEqual({ x: 900, y: 900 });
  });

  it('flattens the radial rings: a neighbour above sits closer than one beside', () => {
    const out = radialLayout(['c', 'n1', 'n2', 'n3', 'n4'], ['n1', 'n2', 'n3', 'n4'].map((id) => ({ source: 'c', target: id })), 'c');
    const ys = Object.values(out).map((p) => Math.abs(p.y));
    const xs = Object.values(out).map((p) => Math.abs(p.x));
    expect(Math.max(...ys)).toBeLessThan(Math.max(...xs));
  });
});

describe('forceLayout with individuals linked to nothing', () => {
  it('packs them in a grid under the linked ones, not on a ring around them', () => {
    const ids = ['a', 'b', 'c', ...Array.from({ length: 12 }, (_, i) => `lone-${i}`)];
    const at = forceLayout(ids, [{ source: 'a', target: 'b' }, { source: 'b', target: 'c' }], { spacing: 100 });
    const bottom = Math.max(at.a.y, at.b.y, at.c.y);
    const lone = ids.slice(3).map((id) => at[id]);
    expect(lone.every((p) => p.y > bottom)).toBe(true);
    expect(new Set(lone.map((p) => `${p.x}:${p.y}`)).size).toBe(12);
    const rows = new Set(lone.map((p) => p.y)).size;
    expect(rows).toBeGreaterThan(1);
    expect(rows).toBeLessThan(12);
  });

  it('lays out a graph with no link at all as before', () => {
    const at = forceLayout(['x', 'y'], [], { spacing: 100 });
    expect(Object.keys(at)).toEqual(['x', 'y']);
  });
});

describe('class filter of an exploration', () => {
  const bucketOf = (classUri: string) => bucketByType(classUri === 'Act' ? 'Process' : 'MaterialEntity');
  const state = {
    ...emptyExploration('g'),
    nodes: {
      p: { id: 'p', label: 'Ada', classUri: 'Person', classLabel: 'Person', graphUri: 'g' },
      o: { id: 'o', label: 'Acme', classUri: 'Organization', classLabel: 'Organization', graphUri: 'g' },
      a: { id: 'a', label: 'Ada at Acme', classUri: 'Act', classLabel: 'Act', graphUri: 'g' },
    },
  };

  it('keeps listing the classes of a category left out, unticked', () => {
    expect(explorationFacets(state, bucketOf).classes.map((item) => item.uri).sort()).toEqual(['Act', 'Organization', 'Person']);
    const filters = { hiddenBuckets: ['Process'], hiddenClasses: [] as string[] };
    const listed = explorationFacets({ ...state, ...filters }, bucketOf).classes;
    expect(listed.map((item) => item.uri).sort()).toEqual(['Act', 'Organization', 'Person']);
    expect(listed.filter((item) => classShown(filters, item)).map((item) => item.uri).sort()).toEqual(['Organization', 'Person']);
  });

  it('ticks a class of a category left out: the category comes back with that class alone', () => {
    const item = { uri: 'Act', bucket: 'Process' };
    expect(toggleClassFilter({ hiddenBuckets: ['Process', 'Site'], hiddenClasses: ['Act'] }, item, ['Act', 'Meeting'])).toEqual({ hiddenBuckets: ['Site'], hiddenClasses: ['Meeting'] });
    expect(toggleClassFilter({ hiddenBuckets: [], hiddenClasses: [] }, item, ['Act'])).toEqual({ hiddenBuckets: [], hiddenClasses: ['Act'] });
  });

  it('leaves the individuals of a hidden class out of the drawing', () => {
    expect(visibleExploration({ ...state, hiddenClasses: ['Person'] }, bucketOf).nodes.map((node) => node.id).sort()).toEqual(['a', 'o']);
  });
});

describe('declutterLabels', () => {
  it('shows the heaviest label of those that overlap, and every label clear of the others', () => {
    const box = (x: number, y: number, width = 40) => ({ x, y, width, height: 12 });
    expect(declutterLabels([box(100, 100), box(110, 104), box(300, 100), null, box(100, 130)])).toEqual([true, false, true, false, true]);
  });
});

describe('packComponents', () => {
  it('moves a class linked to none of the main group in, to just outside it', () => {
    const pos = [
      { x: 0, y: 0, z: 0 },
      { x: 10, y: 0, z: 0 },
      { x: 0, y: 10, z: 0 },
      { x: 1000, y: 0, z: 0 },
    ];
    packComponents(pos, [2, 2, 2, 2], [[0, 1], [1, 2]], 20);
    expect(pos[3].x).toBeLessThan(60);
    expect(pos[3].x).toBeGreaterThan(10);
    // The main group stays where it was.
    expect(pos[0]).toEqual({ x: 0, y: 0, z: 0 });
  });
});
