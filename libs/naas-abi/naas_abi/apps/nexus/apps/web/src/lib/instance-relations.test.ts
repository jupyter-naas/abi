import { describe, expect, it } from 'vitest';
import { draftTargets, groupRelations, relationChanges, relationKey } from './instance-relations';

const EX = 'http://example.org/';

describe('groupRelations', () => {
  it('splits outgoing from incoming and groups each by property', () => {
    const { outgoing, incoming } = groupRelations([
      { role: 'domain', predicate_uri: `${EX}hasCompetitor`, predicate_label: 'has competitor', other_uri: `${EX}b`, other_label: 'Beta' },
      { role: 'domain', predicate_uri: `${EX}hasCompetitor`, predicate_label: 'has competitor', other_uri: `${EX}a`, other_label: 'Alpha' },
      { role: 'domain', predicate_uri: `${EX}basedIn`, predicate_label: '', other_uri: `${EX}paris`, other_label: '' },
      { role: 'range', predicate_uri: `${EX}hasCompetitor`, predicate_label: 'has competitor', other_uri: `${EX}c`, other_label: 'Gamma' },
    ]);
    expect(outgoing).toEqual([
      { uri: `${EX}basedIn`, label: 'basedIn', instances: [{ uri: `${EX}paris`, label: 'paris' }] },
      {
        uri: `${EX}hasCompetitor`,
        label: 'has competitor',
        instances: [
          { uri: `${EX}a`, label: 'Alpha' },
          { uri: `${EX}b`, label: 'Beta' },
        ],
      },
    ]);
    expect(incoming).toEqual([{ uri: `${EX}hasCompetitor`, label: 'has competitor', instances: [{ uri: `${EX}c`, label: 'Gamma' }] }]);
  });

  it('lists a link once and skips one without an instance', () => {
    const link = { role: 'domain' as const, predicate_uri: `${EX}knows`, predicate_label: 'knows', other_uri: `${EX}a`, other_label: 'A' };
    const { outgoing, incoming } = groupRelations([link, link, { ...link, other_uri: '' }]);
    expect(outgoing[0].instances).toHaveLength(1);
    expect(incoming).toEqual([]);
  });
});

describe('relationChanges', () => {
  const groups = groupRelations([
    { role: 'domain', predicate_uri: `${EX}hasCompetitor`, predicate_label: 'has competitor', other_uri: `${EX}a`, other_label: 'A' },
    { role: 'domain', predicate_uri: `${EX}hasCompetitor`, predicate_label: 'has competitor', other_uri: `${EX}b`, other_label: 'B' },
    { role: 'range', predicate_uri: `${EX}isCompetitorOf`, predicate_label: 'is competitor of', other_uri: `${EX}c`, other_label: 'C' },
  ]);

  it('changes nothing without a draft', () => {
    expect(relationChanges(groups, {})).toEqual({ remove: [], add: [] });
    expect(draftTargets(groups.outgoing[0], 'outgoing', {})).toEqual([`${EX}a`, `${EX}b`]);
  });

  it('removes and adds the links edited, outgoing and incoming', () => {
    const draft = {
      [relationKey('outgoing', `${EX}hasCompetitor`)]: [`${EX}a`, `${EX}d`],
      [relationKey('incoming', `${EX}isCompetitorOf`)]: [],
    };
    expect(relationChanges(groups, draft)).toEqual({
      remove: [
        { predicate_uri: `${EX}hasCompetitor`, value: `${EX}b`, kind: 'iri', direction: 'out' },
        { predicate_uri: `${EX}isCompetitorOf`, value: `${EX}c`, kind: 'iri', direction: 'in' },
      ],
      add: [{ predicate_uri: `${EX}hasCompetitor`, value: `${EX}d`, kind: 'iri', direction: 'out' }],
    });
  });
});
