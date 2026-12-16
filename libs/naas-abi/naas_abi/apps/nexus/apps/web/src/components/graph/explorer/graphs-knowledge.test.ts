import { describe, expect, it } from 'vitest';
import { graphHint } from './graphs-knowledge';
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
  it('reads its tab from the URL', () => {
    expect(graphsListTab('tab=knowledge')).toBe('knowledge');
    expect(graphsListTab('tab=instances&graph=a')).toBe('instances');
    expect(graphsListTab('tab=other')).toBeNull();
    expect(graphsListTab('')).toBeNull();
  });
});

describe('a graph named under the Knowledge title', () => {
  it('shows its IRI and where it comes from on hover', () => {
    expect(graphHint(record('http://ontology.naas.ai/graph/people/example', 1, 1))).toBe('http://ontology.naas.ai/graph/people/example\npeople');
    expect(graphHint(record('http://ontology.naas.ai/graph/alstom', 1, 1))).toBe('http://ontology.naas.ai/graph/alstom');
  });
});
