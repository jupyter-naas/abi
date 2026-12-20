import { describe, expect, it } from 'vitest';
import type { DictionaryTerm } from './ontology-dictionary-tree';
import { groupDictionaryTermsByKind } from './ontology-dictionary-tree';

const term = (partial: Pick<DictionaryTerm, 'id' | 'name' | 'type'>): DictionaryTerm => ({
  type: 'entity',
  parents: [],
  ...partial,
});

describe('groupDictionaryTermsByKind', () => {
  it('orders OWL kinds and sorts names inside each group', () => {
    const groups = groupDictionaryTermsByKind([
      term({ id: 'b', name: 'B', type: 'relationship' }),
      term({ id: 'z', name: 'Z', type: 'entity' }),
      term({ id: 'a', name: 'A', type: 'entity' }),
    ]);
    expect(groups.map((group) => group.kind)).toEqual(['entity', 'relationship']);
    expect(groups[0].terms.map((row) => row.name)).toEqual(['A', 'Z']);
    expect(groups[1].label).toBe('Object Properties');
  });
});