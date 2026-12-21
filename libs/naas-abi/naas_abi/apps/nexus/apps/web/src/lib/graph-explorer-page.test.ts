import { describe, expect, it } from 'vitest';
import {
  classBucketResolver,
  graphClassBuckets,
  graphTab,
  graphTabQuery,
  individualPage,
  individualPageQuery,
  individualRecords,
  individualReturn,
  individualsNetwork,
  keptNetworkData,
  individualsView,
  presentIndividualsNetwork,
} from './graph-explorer-page';
import type { ExplorerClass } from './graph-explorer';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';

const en = testTranslator('en');
const text = (value: Text) => (typeof value === 'string' ? value : en(value.key as never, value.values as never));

const BFO = 'http://purl.obolibrary.org/obo/';
const G = 'http://ontology.naas.ai/graph/icade';
const classes: ExplorerClass[] = [
  { uri: 'urn:Client', label: 'Client organisation', count: 1, parents: ['urn:Organization'] },
  { uri: 'urn:Organization', label: 'Organization', count: 0, parents: [`${BFO}BFO_0000040`] },
  { uri: 'urn:Mandate', label: 'Current Mandate', count: 1, parents: [`${BFO}BFO_0000017`] },
  { uri: 'urn:Loose', label: 'Loose', count: 1, parents: [] },
];

describe('graph tabs', () => {
  it('reads the tab from the view, Overview by default', () => {
    expect(graphTab(`graph=${G}&view=instances`)).toBe('overview');
    // The Graphs tab became the Individuals tab's graph views: its old links open there.
    expect(graphTab('view=network')).toBe('individuals');
    expect(graphTab('view=individuals')).toBe('individuals');
    expect(graphTab('view=details')).toBe('details');
    expect(graphTab('')).toBe('overview');
  });

  it('opens the Individuals tab on Explore; the database views by their mode', () => {
    expect(individualsView('view=individuals')).toBe('explore');
    expect(individualsView('view=individuals&mode=clusters')).toBe('clusters');
    expect(individualsView('view=individuals&mode=table')).toBe('table');
    expect(individualsView('view=individuals&mode=gallery')).toBe('gallery');
    expect(individualsView('view=individuals&mode=nonsense')).toBe('explore');
  });

  it('opens a tab and leaves an individual behind', () => {
    const next = new URLSearchParams(graphTabQuery(`graph=${G}&view=individual&selected=urn:a&from=network`, 'individuals'));
    expect(next.get('view')).toBe('individuals');
    expect(next.get('graph')).toBe(G);
    expect(next.has('selected') || next.has('from')).toBe(false);
  });
});

describe('individual page', () => {
  it('opens from a tab and goes back to it', () => {
    const query = individualPageQuery(`graph=${G}&view=individuals`, 'urn:a', { from: 'individuals' });
    expect(individualPage(query)).toEqual({ uri: 'urn:a', graph: G });
    const back = individualReturn(query);
    expect(text(back.label)).toBe('Instances');
    expect(new URLSearchParams(back.query).get('view')).toBe('individuals');
    expect(new URLSearchParams(back.query).has('selected')).toBe(false);
  });

  it('keeps the first origin from one individual to the next', () => {
    const first = individualPageQuery(`graph=${G}&view=individuals&mode=clusters`, 'urn:a', { from: 'individuals' });
    const second = individualPageQuery(first, 'urn:b');
    expect(individualPage(second)?.uri).toBe('urn:b');
    expect(text(individualReturn(second).label)).toBe('Instances');
    // Back where it was opened from: the same view of the Individuals tab.
    expect(individualsView(individualReturn(second).query)).toBe('clusters');
  });

  it('opened from the sidebar across graphs, carries its graph and goes back to the instances', () => {
    const query = individualPageQuery('classFilter=urn:Client&view=instances', 'urn:a', { from: null, graph: G });
    expect(individualPage(query)).toEqual({ uri: 'urn:a', graph: G });
    expect(text(individualReturn(query).label)).toBe('Instances');
    expect(new URLSearchParams(individualReturn(query).query).get('view')).toBe('instances');
  });

  it('is no page without an individual', () => {
    expect(individualPage('view=individual')).toBeNull();
    expect(individualPage('view=instances&selected=urn:a')).toBeNull();
  });
});

describe('BFO buckets of a graph', () => {
  it('resolves a class through the catalog superclasses', () => {
    const bucketOf = classBucketResolver(classes, []);
    expect(bucketOf('urn:Client').type).toBe('Material Entity');
    expect(bucketOf('urn:Mandate').type).toBe('Realizable');
    expect(bucketOf('urn:Loose').type).toBe('Unknown');
    expect(bucketOf('').type).toBe('Unknown');
  });

  it('resolves through the dictionary when the catalog stops short', () => {
    const bucketOf = classBucketResolver(classes, [
      { id: 'urn:Loose', name: 'Loose', type: 'entity', parents: [{ id: `${BFO}BFO_0000015`, name: 'process' }] },
    ]);
    expect(bucketOf('urn:Loose').type).toBe('Process');
  });

  it('resolves through the catalog equivalent classes of the schema graph', () => {
    const bucketOf = classBucketResolver(
      [
        { uri: 'urn:Skill', label: 'Skill', count: 3, parents: ['urn:Quality'] },
        { uri: 'urn:Quality', label: 'Quality', count: 0, parents: [], equivalents: [`${BFO}BFO_0000019`] },
      ],
      [],
    );
    expect(bucketOf('urn:Skill').type).toBe('Quality');
  });

  it('groups the sidebar classes by bucket, nested under their superclasses', () => {
    const shown = classes.filter((item) => item.count > 0);
    const groups = graphClassBuckets(shown, classes, []);
    const of = (type: string) => groups.find((group) => group.bucket.type === type)?.terms.map((term) => term.id);
    expect(of('Material Entity')).toEqual(['urn:Client']);
    expect(of('Realizable')).toEqual(['urn:Mandate']);
    expect(of('Unknown')).toEqual(['urn:Loose']);
  });
});

describe('individuals', () => {
  const bucketOf = classBucketResolver(classes, []);
  const items = [
    { uri: 'urn:icade', label: 'Icade', graph_uri: G, class_uri: 'urn:Client', class_label: 'Client organisation', domain_relations_count: 2, range_relations_count: 1, properties_count: 2 },
    { uri: 'urn:mandate', label: '', graph_uri: G, class_uri: 'urn:Mandate', class_label: '' },
  ];

  it('become records with their class bucket', () => {
    const [icade, mandate] = individualRecords(items, bucketOf);
    expect(icade).toMatchObject({ label: 'Icade', bucket: { type: 'Material Entity' }, outgoing: 2, incoming: 1, properties: 2 });
    expect(mandate).toMatchObject({ label: 'mandate', classLabel: 'Mandate', bucket: { type: 'Realizable' }, outgoing: null });
  });

  it('are drawn in their bucket without relations, then with them on demand', () => {
    const data = {
      items,
      neighbors: [{ uri: 'urn:fm', label: 'Example Org', graph_uri: G, class_uri: '', class_label: '' }],
      relations: [
        { source: 'urn:mandate', target: 'urn:icade', predicate: 'urn:for', label: 'for' },
        { source: 'urn:icade', target: 'urn:fm', predicate: 'urn:audited', label: 'audited by' },
        { source: 'urn:icade', target: 'urn:fm', predicate: 'urn:audited', label: 'audited by' },
      ],
    };
    const off = individualsNetwork(data, bucketOf, { relations: false });
    expect(off.nodes.map((node) => [node.id, node.type, node.properties.detail])).toEqual([
      ['urn:icade', 'Material Entity', 'Client organisation'],
      ['urn:mandate', 'Realizable', 'Mandate'],
    ]);
    expect(off.edges).toEqual([]);
    const on = individualsNetwork(data, bucketOf, { relations: true });
    expect(on.nodes.map((node) => node.id)).toEqual(['urn:icade', 'urn:mandate', 'urn:fm']);
    expect(on.edges.map((edge) => edge.label)).toEqual(['for', 'audited by']);
  });
});

describe('graph network view', () => {
  const data = {
    items: [
      { uri: 'urn:a', label: 'Alpha', class_uri: 'urn:Client', class_label: 'Client organisation' },
      { uri: 'urn:b', label: 'Beta', class_uri: 'urn:Mandate', class_label: 'Current Mandate' },
    ],
    neighbors: [
      { uri: 'urn:n1', label: 'Near A', class_uri: 'urn:Loose', class_label: 'Loose' },
      { uri: 'urn:n2', label: 'Near B', class_uri: 'urn:Loose', class_label: 'Loose' },
    ],
    relations: [
      { source: 'urn:a', target: 'urn:b', predicate: 'urn:p', label: 'p' },
      { source: 'urn:a', target: 'urn:n1', predicate: 'urn:p', label: 'p' },
      { source: 'urn:b', target: 'urn:n2', predicate: 'urn:p', label: 'p' },
    ],
  };

  it('keeps everything without a search', () => {
    expect(keptNetworkData(data, null)).toBe(data);
  });

  it('keeps the searched individuals, their relations and the neighbours they reach', () => {
    const kept = keptNetworkData(data, new Set(['urn:a']));
    expect(kept.items.map((item) => item.uri)).toEqual(['urn:a']);
    expect(kept.neighbors?.map((item) => item.uri)).toEqual(['urn:n1']);
    const network = individualsNetwork(kept, () => ({ type: 'Unknown' }) as never, { relations: true });
    expect(network.nodes.map((node) => node.id)).toEqual(['urn:a', 'urn:n1']);
    expect(network.edges.map((edge) => edge.target)).toEqual(['urn:n1']);
  });

  it('writes the asked properties after the class', () => {
    const bucketOf = classBucketResolver(classes, []);
    const network = individualsNetwork(data, bucketOf, { relations: false });
    const records = individualRecords(
      [{ ...data.items[0], domain_relations_count: 2, range_relations_count: 1, properties_count: 1 }, data.items[1]],
      bucketOf,
      G,
    );
    expect(presentIndividualsNetwork(network, records, [], text)).toBe(network);
    const shown = presentIndividualsNetwork(network, records, ['class', 'outgoing', 'properties', 'iri'], text);
    expect(shown.nodes[0].properties.detail).toBe('Client organisation · 2 outgoing · 1 property · urn:a');
    // No count read: the line is left out.
    expect(shown.nodes[1].properties.detail).toBe('Current Mandate · urn:b');
  });
});
