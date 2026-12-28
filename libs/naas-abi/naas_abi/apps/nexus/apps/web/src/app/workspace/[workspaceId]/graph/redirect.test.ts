import { describe, expect, it } from 'vitest';

import { graphHomePath, graphHomeRedirect } from './redirect';

describe('graphHomePath', () => {
  it('opens the explorer, or the creation page an old `view` link names', () => {
    expect(graphHomePath('/workspace/ws-1/graph')).toBe('/workspace/ws-1/graph/explorer');
    expect(graphHomePath('/workspace/ws-1/graph', 'create-graph')).toBe('/workspace/ws-1/graph/create-graph');
    expect(graphHomePath('/workspace/ws-1/graph', 'create-individual')).toBe('/workspace/ws-1/graph/create-individual');
    expect(graphHomePath('/workspace/ws-1/graph', 'network')).toBe('/workspace/ws-1/graph/explorer');
    expect(graphHomePath('/workspace/ws-1/graph', 'constructor')).toBe('/workspace/ws-1/graph/explorer');
  });
});

describe('graphHomeRedirect', () => {
  it('matches a workspace bare /graph only, at both prefixes', () => {
    expect(graphHomeRedirect('/workspace/ws-1/graph')).toBe('/workspace/ws-1/graph/explorer');
    expect(graphHomeRedirect('/org/acme/workspace/ws-1/graph/', '?view=create-graph')).toBe('/org/acme/workspace/ws-1/graph/create-graph');
    expect(graphHomeRedirect('/workspace/ws-1/graph/explorer')).toBeNull();
    expect(graphHomeRedirect('/workspace/ws-1/ontology')).toBeNull();
    expect(graphHomeRedirect('/graph')).toBeNull();
  });
});
