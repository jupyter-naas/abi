import { describe, expect, it } from 'vitest';
import { testTranslator } from '@/i18n/testing';
import {
  graphLevelFits,
  resourceCellValues,
  resourceColumns,
  resourceExportHeaders,
  resourceExportRow,
  resourceRows,
  resourceSearchTexts,
  withOntologies,
  type ResourceEntry,
  type ResourceText,
} from './resource-access-model';

const en = testTranslator('en');
/** The table's words in English, as the page gives them. */
const text: ResourceText = {
  access: (access) => en(`settings.workspace.shared.resourceAccess.access.${access}`),
  yesNo: (value) => en(value ? 'common.yes' : 'common.no'),
  availability: (available) =>
    en(available ? 'settings.workspace.shared.resourceAccess.available' : 'settings.workspace.shared.resourceAccess.unavailable'),
};
const heading = (id: string) => id;

const entry = (over: Partial<ResourceEntry> & Pick<ResourceEntry, 'id'>): ResourceEntry => ({
  name: over.id,
  description: '',
  available: true,
  ...over,
});

const people = entry({ id: 'people', name: 'People' });
const schema = entry({ id: 'schema', name: 'Schema', read_only: true });
const mine = entry({ id: 'mine', name: 'Mine', owned: true });
const gone = entry({ id: 'gone', name: 'Gone', available: false });

describe('what the draft gives each resource', () => {
  it('ontologies: enabled or not', () => {
    const [on, off] = resourceRows('ontologies', [people, gone], { enabled: ['people'] });
    expect([on!.access, off!.access]).toEqual(['enabled', 'disabled']);
    expect(resourceCellValues(on!, 'enabled', text)).toEqual(['Enabled']);
    expect(resourceCellValues(off!, 'availability', text)).toEqual(['Unavailable']);
  });

  it('ontologies: every file enables each row; taking one back names the others (#2016)', () => {
    const every = { every: true, enabled: ['people', 'gone'] };
    expect(resourceRows('ontologies', [people, gone], every).map((row) => row.enabled)).toEqual([true, true]);
    expect(resourceRows('ontologies', [people], { every: true }).map((row) => row.enabled)).toEqual([true]);
    expect(withOntologies(every, ['gone'], false)).toEqual({ every: false, enabled: ['people'] });
    expect(withOntologies(every, ['gone'], true)).toEqual({ every: true, enabled: ['people', 'gone'] });
  });

  it('ontologies: the platform ontology is enabled whatever the draft says (#2234)', () => {
    const platform = entry({ id: 'naas_abi:platformontology.ttl', name: 'Platform Ontology', platform: true });
    const [row] = resourceRows('ontologies', [platform], { enabled: [] });
    expect([row!.enabled, row!.access]).toEqual([true, 'enabled']);
  });

  it('graphs: edit, read or none; a read-only graph is never editable; owned graphs when included', () => {
    const rows = resourceRows('graphs', [people, schema, mine, gone], {
      read: ['gone', 'schema'],
      write: ['people', 'schema'],
      include_owned: true,
    });
    expect(rows.map((row) => row.access)).toEqual(['edit', 'read', 'edit', 'read']);
    const [, readOnly] = rows;
    expect(resourceCellValues(readOnly!, 'read', text)).toEqual(['Yes']);
    expect(resourceCellValues(readOnly!, 'edit', text)).toEqual(['No']);
    expect(resourceRows('graphs', [mine], {})[0]!.access).toBe('none');
    expect(resourceRows('graphs', [people], { read_all: true })[0]!.access).toBe('read');
  });

  it('graphs: one the organization shares is read, said so, and not taken back here', () => {
    const [shared, also] = resourceRows('graphs', [people, mine], {
      organization: ['people', 'mine'],
      write: ['mine'],
    });
    expect([shared!.access, shared!.organizationShared, shared!.readable]).toEqual(['read', true, true]);
    // Written here too: edit wins, the organization's read stays.
    expect([also!.access, also!.organizationShared]).toEqual(['edit', true]);
    expect(graphLevelFits(shared!, 'read', {})).toBe(false);
    expect(graphLevelFits(shared!, 'edit', {})).toBe(true);
    expect(resourceRows('graphs', [people], {})[0]!.organizationShared).toBe(false);
  });
});

describe('the resource table (as Settings › Users)', () => {
  it('has the columns of its kind', () => {
    expect(resourceColumns('ontologies', heading).map((c) => c.id)).toEqual(['name', 'enabled', 'availability']);
    expect(resourceColumns('graphs', heading).map((c) => c.id)).toEqual(['name', 'read', 'edit', 'availability']);
  });

  it('searches the name, the description, the access and the availability', () => {
    const [row] = resourceRows('graphs', [{ ...gone, description: 'Old data' }], { read: ['gone'] });
    expect(resourceSearchTexts(row!, text)).toEqual(['Gone', 'Old data', 'Read only', 'Unavailable']);
  });

  it('exports a row as the table shows it', () => {
    const [graph] = resourceRows('graphs', [people], { write: ['people'] });
    expect(resourceExportHeaders('graphs', heading)).toHaveLength(resourceExportRow('graphs', graph!, text).length);
    expect(resourceExportRow('graphs', graph!, text)).toEqual(['People', 'people', '', 'Yes', 'Yes', 'Available']);
    const [ontology] = resourceRows('ontologies', [people], {});
    expect(resourceExportRow('ontologies', ontology!, text)).toEqual(['People', 'people', '', 'No', 'Available']);
  });
});
