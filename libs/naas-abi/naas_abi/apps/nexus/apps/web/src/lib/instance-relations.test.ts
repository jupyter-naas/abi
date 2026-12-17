import { describe, expect, it } from 'vitest';
import { groupRelations } from './instance-relations';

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
