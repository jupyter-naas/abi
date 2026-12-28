import { describe, expect, it } from 'vitest';
import type { DictionaryTerm } from './ontology-dictionary-tree';
import {
  bfoBucketSubclassChain,
  BUCKET_DETAIL_PAGE,
  classesInBfoBucket,
  filterOntologyGapItems,
  ontologyClassBfoBucketBars,
  ontologyGapItems,
  ontologyGapReasonCounts,
  searchBucketClasses,
} from './ontology-hierarchy-quality';

const path = '/people.ttl';
const BFO = 'http://purl.obolibrary.org/obo/';

const entity = (partial: Partial<DictionaryTerm> & Pick<DictionaryTerm, 'id' | 'name'>): DictionaryTerm => ({
  type: 'entity',
  parents: [],
  ...partial,
});

describe('ontology hierarchy quality', () => {
  it('lists terms missing metadata or a BFO bucket', () => {
    const terms: DictionaryTerm[] = [
      entity({
        id: 'abi:Person', name: 'Person', bfoBucket: `${BFO}BFO_0000040`,
        metadata: { label: [path], definition: [path], example: [path] },
      }),
      entity({ id: 'abi:Site', name: 'Site', bfoBucket: `${BFO}BFO_0000029`, metadata: { label: [path], definition: [], example: [] } }),
      entity({ id: 'abi:Vague', name: 'Vague', bfoBucket: null, metadata: { label: [], definition: [], example: [] } }),
    ];
    const gaps = ontologyGapItems(terms, path);
    expect(gaps.map((gap) => gap.term.name)).toEqual(['Site', 'Vague']);
    expect(gaps.find((gap) => gap.term.name === 'Site')!.reasons).toEqual(['definition', 'example']);
    expect(gaps.find((gap) => gap.term.name === 'Vague')!.reasons).toContain('bfoBucket');
    expect(ontologyGapReasonCounts(gaps)).toEqual({ label: 1, definition: 2, example: 2, bfoBucket: 1 });
    expect(filterOntologyGapItems(gaps, ['definition']).map((gap) => gap.term.name)).toEqual(['Site', 'Vague']);
    expect(filterOntologyGapItems(gaps, []).map((gap) => gap.term.name)).toEqual(['Site', 'Vague']);
    expect(filterOntologyGapItems(gaps, ['label', 'bfoBucket']).map((gap) => gap.term.name)).toEqual(['Vague']);
  });

  it('orders BFO buckets by descending count with unknown separated', () => {
    const terms: DictionaryTerm[] = [
      entity({ id: 'a', name: 'A', bfoBucket: `${BFO}BFO_0000040`, metadata: { label: [path], definition: [path], example: [path] } }),
      entity({ id: 'b', name: 'B', bfoBucket: `${BFO}BFO_0000015`, metadata: { label: [path], definition: [path], example: [path] } }),
      { type: 'relationship', id: 'abi:knows', name: 'knows', parents: [], metadata: { label: [path], definition: [], example: [] } },
    ];
    const result = ontologyClassBfoBucketBars(terms);
    expect(result.total).toBe(2);
    expect(result.unknown.count).toBe(0);
    expect(result.buckets).toHaveLength(7);
    expect(result.buckets.slice(0, 2).map((bar) => bar.count)).toEqual([1, 1]);
    expect(result.buckets.slice(0, 2).map((bar) => bar.key).sort()).toEqual(['Material Entity', 'Process']);
    expect(result.buckets.filter((bar) => bar.count === 0)).toHaveLength(5);
    expect(result.buckets.slice(-5).every((bar) => bar.count === 0)).toBe(true);
    expect(result.buckets.find((bar) => bar.key === 'Material Entity')?.pctOfTotal).toBe(0.5);
    const whoKey = result.buckets.find((bar) => bar.key === 'Material Entity')!.key;
    expect(classesInBfoBucket(terms, whoKey).map((term) => term.id)).toEqual(['a']);
  });

  it('formats subclass chain for BFO bucket determination', () => {
    const agent: DictionaryTerm = {
      type: 'entity', id: 'abi:Agent', name: 'Agent', parents: [{ id: `${BFO}BFO_0000040`, name: 'material entity' }],
      bfoBucket: `${BFO}BFO_0000040`,
    };
    const person: DictionaryTerm = {
      type: 'entity', id: 'abi:Person', name: 'Person', parents: [{ id: 'abi:Agent', name: 'Agent' }],
      bfoBucket: `${BFO}BFO_0000040`, bfoAncestors: ['abi:Agent', `${BFO}BFO_0000040`],
    };
    expect(bfoBucketSubclassChain(person, [person, agent])).toBe('Agent › BFO_0000040');
  });

  it('searches the classes of a bucket by every word of their name or IRI', () => {
    const members = [
      entity({ id: 'http://example.org/onto/Person', name: 'Person' }),
      entity({ id: 'http://example.org/onto/Organization', name: 'Organisation légale' }),
      entity({ id: 'http://example.org/hr/EmployeeRole', name: 'Employee role' }),
    ];
    expect(searchBucketClasses(members, '  ')).toBe(members);
    expect(searchBucketClasses(members, 'LEGALE').map((term) => term.name)).toEqual(['Organisation légale']);
    expect(searchBucketClasses(members, 'hr role').map((term) => term.name)).toEqual(['Employee role']);
    expect(searchBucketClasses(members, 'example.org/onto')).toHaveLength(2);
    expect(searchBucketClasses(members, 'nothing')).toEqual([]);
    expect(BUCKET_DETAIL_PAGE).toBe(100);
  });
});
