import { describe, expect, it } from 'vitest';
import { graphHint, graphsKnowledgeBadges, graphsTitle } from './graphs-knowledge';
import { graphsListTab } from './knowledge-graph-page';
import type { GraphRecord } from './graphs-database';

const record = (uri: string, triples: number | null, instances: number | null): GraphRecord => ({
  uri,
  label: uri,
  role: 'unknown',
  triples,
  instances,
  classes: null,
  owner: null,
  access: null,
  updatedAt: null,
  description: null,
  pending: triples === null,
  unavailable: [],
});

describe('the Knowledge tab of several graphs', () => {
  it('adds up their triples and individuals, a graph still counted adding nothing', () => {
    const badges = graphsKnowledgeBadges([record('a', 10, 2), record('b', 5, 3), record('c', null, null)]);
    expect(badges.map((b) => [b.unit, b.value])).toEqual([
      ['triples', 15],
      ['individuals', 5],
    ]);
    expect(graphsKnowledgeBadges([record('c', null, null)])).toEqual([]);
  });

  it('is titled by how many graphs', () => {
    expect(graphsTitle(1)).toBe('1 Graph');
    expect(graphsTitle(2)).toBe('2 Graphs');
  });

  it('reads its tab from the URL', () => {
    expect(graphsListTab('tab=knowledge')).toBe('knowledge');
    expect(graphsListTab('tab=instances&graph=a')).toBe('instances');
    expect(graphsListTab('tab=other')).toBeNull();
    expect(graphsListTab('')).toBeNull();
  });
});

describe('a graph named under the Knowledge title', () => {
  it('shows its IRI and where it comes from on hover', () => {
    expect(graphHint(record('http://ontology.naas.ai/graph/people/forvismazars', 1, 1))).toBe('http://ontology.naas.ai/graph/people/forvismazars\npeople');
    expect(graphHint(record('http://ontology.naas.ai/graph/alstom', 1, 1))).toBe('http://ontology.naas.ai/graph/alstom');
  });
});
