import { describe, expect, it } from 'vitest';
import { buildDictionaryTree, type DictionaryTerm } from './ontology-dictionary-tree';
import { buildClassHierarchyFlow } from './ontology-class-hierarchy-flow';

const entity = (id: string, name: string, parent_id?: string): DictionaryTerm => ({
  id,
  name,
  type: 'entity',
  parents: parent_id ? [{ id: parent_id, name: 'Parent' }] : [],
  parent_id,
  parent_name: parent_id ? 'Parent' : undefined,
});

describe('buildClassHierarchyFlow', () => {
  it('lays roots and children out with edges between them', () => {
    const tree = buildDictionaryTree([entity('urn:child', 'Child', 'urn:parent'), entity('urn:parent', 'Parent')]);
    const { nodes, edges } = buildClassHierarchyFlow(tree);
    expect(nodes).toHaveLength(2);
    expect(edges).toEqual([{ id: 'entity:urn:parent->entity:urn:child', source: 'entity:urn:parent', target: 'entity:urn:child' }]);
    const parent = nodes.find((node) => node.id === 'entity:urn:parent')!;
    const child = nodes.find((node) => node.id === 'entity:urn:child')!;
    expect(child.y).toBeGreaterThan(parent.y);
  });
});