import { describe, expect, it } from 'vitest';
import { bucketByType } from '@/lib/graph-exploration';
import { instanceNetwork } from './graph-clusters-mode';

const bucketOf = (classUri: string) => bucketByType(classUri.endsWith('Act') ? 'Process' : 'MaterialEntity');

describe('instanceNetwork', () => {
  const page = {
    items: [
      { uri: 'p1', label: 'Ada', class_uri: 'Person' },
      { uri: 'o1', label: 'Acme', class_uri: 'Organization' },
    ],
    neighbors: [{ uri: 'a1', label: 'Ada at Acme', class_uri: 'WorkAct' }, { uri: 'p1', label: 'Ada', class_uri: 'Person' }],
    relations: [
      { source: 'a1', target: 'p1', predicate: 'has participant' },
      { source: 'a1', target: 'o1', predicate: 'for organization' },
      { source: 'a1', target: 'o1', predicate: 'for organization' },
    ],
  };

  it('draws each individual and relation once', () => {
    const model = instanceNetwork(page, bucketOf);
    expect(model.nodes.map((node) => node.id)).toEqual(['p1', 'o1', 'a1']);
    expect(model.relations).toHaveLength(2);
    expect(model.degree.get('a1')).toBe(2);
  });

  it('leaves out the individuals of a hidden class, and their relations', () => {
    const model = instanceNetwork(page, bucketOf, '', (classUri) => classUri === 'Organization');
    expect(model.nodes.map((node) => node.id)).toEqual(['p1', 'a1']);
    expect(model.relations.map((relation) => relation.target)).toEqual(['p1']);
  });

  it('keeps the individuals whose name holds the search', () => {
    expect(instanceNetwork(page, bucketOf, 'acme').nodes.map((node) => node.id)).toEqual(['o1', 'a1']);
  });
});
