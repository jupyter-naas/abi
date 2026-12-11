import { describe, expect, it } from 'vitest';
import type { Filter } from '@/components/database-view/model';
import {
  facetChoices,
  facetParams,
  facetsKey,
  facetsOfFilters,
  facetsOfParams,
  filtersOfFacets,
  hasFacets,
  noFacets,
  withFacet,
} from './activity-facets';
import type { EventSummary, EventTypeRow } from './activity-types';

const KV = 'http://ontology.naas.ai/abi/keyvalue/KeyValueSet';
const BUS_ERROR = 'http://ontology.naas.ai/abi/bus/BusError';

const filter = (property: string, operator: Filter['operator'], value: string): Filter => ({
  id: `${property}${operator}${value}`,
  property,
  operator,
  value,
});

describe('the Events facets', () => {
  it("are the view's is and is-not filters, blanks and other operators left to nobody", () => {
    const facets = facetsOfFilters([
      filter('actor', 'is', 'usr_1'),
      filter('actor', 'is', 'usr_2'),
      filter('actor', 'is', 'usr_1'),
      filter('service', 'is_not', 'bus'),
      filter('workspace', 'is', '  '),
      filter('type', 'contains', 'Key'),
      filter('seq', 'is', '4'),
    ]);

    expect(facets).toEqual({
      ...noFacets(),
      actor: { any: ['usr_1', 'usr_2'], none: [] },
      service: { any: [], none: ['bus'] },
    });
    expect(hasFacets(facets)).toBe(true);
    expect(hasFacets(facetsOfFilters([filter('actor', 'is', '')]))).toBe(false);
  });

  it('round-trip through the filters and the URL, in a stable order', () => {
    const facets = { ...withFacet(noFacets(), 'type', [KV, BUS_ERROR]), workspace: { any: ['w1'], none: ['w2'] } };

    expect(facetsOfFilters(filtersOfFacets(facets))).toEqual(facets);
    expect(facetParams(facets)).toEqual([
      ['type', KV],
      ['type', BUS_ERROR],
      ['workspace', 'w1'],
      ['not_workspace', 'w2'],
    ]);
    expect(facetsOfParams(new URLSearchParams(facetParams(facets)))).toEqual(facets);
  });

  it('compare by what they narrow, not by their order', () => {
    const one = withFacet(noFacets(), 'actor', ['a', 'b']);
    const other = withFacet(noFacets(), 'actor', ['b', 'a']);
    expect(facetsKey(one)).toBe(facetsKey(other));
    expect(facetsKey(one)).not.toBe(facetsKey(withFacet(noFacets(), 'workspace', ['a', 'b'])));
  });

  it("offer the types, the services, and the frame's actors and workspaces by name", () => {
    const types: EventTypeRow[] = [
      { uri: KV, label: 'KeyValueSet', service: 'keyvalue', count: 1, last_at: null, registered: true },
      { uri: BUS_ERROR, label: 'BusError', service: 'bus', count: 1, last_at: null, registered: true },
    ];
    const summary = {
      services: [{ service: 'platform', count: 2 }],
      facets: {
        actors: [{ actor: 'usr_1', count: 3, name: 'Ada' }, { actor: 'usr_2', count: 1 }],
        workspaces: [{ workspace: 'w1', count: 2, name: 'Research' }],
      },
    } as unknown as EventSummary;

    const choices = facetChoices(types, summary);

    expect(choices.type).toEqual([
      { value: BUS_ERROR, label: 'BusError' },
      { value: KV, label: 'KeyValueSet' },
    ]);
    expect(choices.service.map((c) => c.value)).toEqual(['bus', 'keyvalue', 'platform']);
    expect(choices.actor).toEqual([
      { value: 'usr_1', label: 'Ada (usr_1)' },
      { value: 'usr_2', label: 'usr_2' },
    ]);
    expect(choices.workspace).toEqual([{ value: 'w1', label: 'Research (w1)' }]);
    // Without a summary yet: the types only.
    expect(facetChoices(types, null).actor).toEqual([]);
  });
});
