import { describe, expect, it } from 'vitest';
import {
  DEFAULT_LOGO_PREDICATE,
  draftLogo,
  groupProperties,
  isDirty,
  logoOfLogoInstance,
  logoPredicate,
  orderFields,
  RDF_TYPE,
  saveChanges,
} from './instance-page-draft';

const LABEL = 'http://www.w3.org/2000/01/rdf-schema#label';
const LOGO = 'http://ontology.example.org/logo';
const LOGO_PATH = 'http://ontology.example.org/logo_path';
const PERSON = 'http://example.org/Person';
const AGENT = 'http://example.org/Agent';

const rows = [
  { predicate_uri: LABEL, predicate_label: 'label', value: 'Acme' },
  { predicate_uri: LOGO, predicate_label: 'logo', value: 'https://cdn.example.org/a.png' },
  { predicate_uri: LOGO, predicate_label: 'logo', value: 'https://cdn.example.org/b.png' },
  { predicate_uri: LOGO_PATH, predicate_label: 'logo_path', value: 'acme/logo.png' },
];
const same = { from: PERSON, to: PERSON };

describe('instance page draft', () => {
  it('groups a property with several literals into one field', () => {
    const groups = groupProperties(rows);
    expect(groups.find((g) => g.uri === LOGO)?.values).toEqual(['https://cdn.example.org/a.png', 'https://cdn.example.org/b.png']);
    expect(groups.filter((g) => g.uri === LOGO)).toHaveLength(1);
  });

  it('saves an edited value as its old triple removed and its new one added', () => {
    const groups = groupProperties(rows);
    const draft = { [LABEL]: ['Acme Corp'], [LOGO]: ['https://cdn.example.org/a.png'] };
    expect(saveChanges(groups, draft, same)).toEqual({
      remove: [
        { predicate_uri: LABEL, value: 'Acme', kind: 'literal' },
        { predicate_uri: LOGO, value: 'https://cdn.example.org/b.png', kind: 'literal' },
      ],
      add: [{ predicate_uri: LABEL, value: 'Acme Corp', kind: 'literal' }],
    });
  });

  it('drops a value emptied, and changes the type as its rdf:type triple', () => {
    const groups = groupProperties(rows);
    const { remove, add } = saveChanges(groups, { [LOGO_PATH]: [''] }, { from: PERSON, to: AGENT });
    expect(remove).toEqual([
      { predicate_uri: LOGO_PATH, value: 'acme/logo.png', kind: 'literal' },
      { predicate_uri: RDF_TYPE, value: PERSON, kind: 'iri' },
    ]);
    expect(add).toEqual([{ predicate_uri: RDF_TYPE, value: AGENT, kind: 'iri' }]);
  });

  it('is clean until something changes', () => {
    const groups = groupProperties(rows);
    expect(isDirty(groups, {}, same)).toBe(false);
    expect(isDirty(groups, { [LABEL]: ['Acme'] }, same)).toBe(false);
    expect(isDirty(groups, { [LABEL]: ['Acme '] }, same)).toBe(false);
    expect(isDirty(groups, { [LABEL]: ['Acme 2'] }, same)).toBe(true);
  });

  it('shows a logo URL first, then a logo path; a new logo goes in the instance\'s own logo property', () => {
    const groups = groupProperties(rows);
    expect(draftLogo(groups, {})).toEqual({ kind: 'url', value: 'https://cdn.example.org/a.png' });
    expect(draftLogo(groups, { [LOGO]: [] })).toEqual({ kind: 'path', value: 'acme/logo.png' });
    expect(logoPredicate(groups, 'url')).toBe(LOGO);
    expect(logoPredicate(groupProperties([rows[0]]), 'url')).toBe(DEFAULT_LOGO_PREDICATE);
    expect(draftLogo(groupProperties([rows[0]]), { [DEFAULT_LOGO_PREDICATE]: ['https://x.example.org/l.png'] })).toEqual({
      kind: 'url',
      value: 'https://x.example.org/l.png',
    });
  });

  it('reads a hasLogo instance\'s logo url, else its storage path', () => {
    expect(
      logoOfLogoInstance([
        { predicate_uri: 'http://example.org/logo_storage_path', predicate_label: 'logo storage path', value: 'a/b.png' },
        { predicate_uri: 'http://example.org/logo_url', predicate_label: 'logo url', value: 'https://cdn.example.org/l.png' },
      ]),
    ).toEqual({ kind: 'url', value: 'https://cdn.example.org/l.png' });
    expect(logoOfLogoInstance([{ predicate_uri: 'http://example.org/logo_storage_path', predicate_label: 'logo storage path', value: 'a/b.png' }])).toEqual({
      kind: 'path',
      value: 'a/b.png',
    });
  });
});

describe('orderFields', () => {
  it('keeps the label and altLabel apart, then the properties by name, alphabetically', () => {
    const groups = groupProperties([
      { predicate_uri: 'http://example.org/website', predicate_label: 'website url', value: 'x' },
      { predicate_uri: LOGO_PATH, predicate_label: 'logo_path', value: 'a/b.png' },
      { predicate_uri: 'http://www.w3.org/2004/02/skos/core#altLabel', predicate_label: 'altLabel', value: 'ACME' },
      { predicate_uri: LABEL, predicate_label: 'label', value: 'Acme' },
      { predicate_uri: LOGO, predicate_label: 'Logo', value: 'https://example.org/l.png' },
      { predicate_uri: 'http://example.org/code', predicate_label: 'code_isin', value: 'X1' },
    ]);
    const { label, altLabel, rest } = orderFields(groups);
    expect(label?.uri).toBe(LABEL);
    expect(altLabel?.label).toBe('altLabel');
    expect(rest.map((group) => group.label)).toEqual(['code_isin', 'Logo', 'logo_path', 'website url']);
  });

  it('has no label field when the instance has none', () => {
    const { label, rest } = orderFields(groupProperties([{ predicate_uri: LOGO, predicate_label: 'logo', value: 'u' }]));
    expect(label).toBeNull();
    expect(rest).toHaveLength(1);
  });
});
