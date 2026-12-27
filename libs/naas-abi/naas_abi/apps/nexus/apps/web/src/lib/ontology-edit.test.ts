import { describe, expect, it } from 'vitest';
import {
  editableSource,
  importFileError,
  ontologyChanges,
  termChanges,
  termDraft,
  termDraftError,
  typedIri,
} from './ontology-edit';
import type { DictionaryTerm } from './ontology-dictionary-tree';

const term = (overrides: Partial<DictionaryTerm> = {}): DictionaryTerm => ({
  id: 'https://example.org/zoo/Cat',
  name: 'Cat',
  type: 'entity',
  description: 'A small feline.',
  parents: [{ id: 'https://example.org/zoo/Animal', name: 'Animal' }],
  sources: [
    { path: 'abi/ontologies/Zoo.ttl', name: 'Zoo module', moduleName: 'abi' },
    { path: 'https://example.org/zoo', name: 'Zoo', moduleName: 'Workspace' },
  ],
  ...overrides,
} as DictionaryTerm);

describe('editableSource', () => {
  it('names the source the caller may change here', () => {
    const meta = new Map([
      ['abi/ontologies/Zoo.ttl', { editable: false }],
      ['https://example.org/zoo', { editable: true }],
    ]);
    expect(editableSource(term(), meta)).toBe('https://example.org/zoo');
  });

  it('is null for a term of read-only ontologies only, or before the list is read', () => {
    expect(editableSource(term(), new Map([['https://example.org/zoo', { editable: false }]]))).toBeNull();
    expect(editableSource(term(), undefined)).toBeNull();
    expect(editableSource(term({ sources: [] }), new Map())).toBeNull();
  });
});

describe('termChanges', () => {
  it('is null when nothing changed, the order of links included', () => {
    const before = termDraft(term({ parents: [{ id: 'a', name: 'A' }, { id: 'b', name: 'B' }] }));
    expect(termChanges(before, { ...before, parents: ['b', 'a'] }, 'entity')).toBeNull();
    expect(termChanges(before, { ...before, label: ' Cat ' }, 'entity')).toBeNull();
  });

  it('gives what changed, trimmed', () => {
    const before = termDraft(term());
    expect(termChanges(before, { ...before, label: ' House cat ', definition: '' }, 'entity')).toEqual({
      label: 'House cat',
      definition: '',
    });
    expect(termChanges(before, { ...before, parents: [] }, 'entity')).toEqual({ parents: [] });
  });

  it('sends a domain and a range for a property only, and no classes for an individual', () => {
    const before = termDraft(term());
    const after = { ...before, domain: ['x'], range: ['y'], parents: ['z'] };
    expect(termChanges(before, after, 'entity')).toEqual({ parents: ['z'] });
    expect(termChanges(before, after, 'relationship')).toEqual({ parents: ['z'], domain: ['x'], range: ['y'] });
    expect(termChanges(before, after, 'individual')).toBeNull();
  });

  it('refuses an empty label', () => {
    expect(termDraftError({ ...termDraft(term()), label: '  ' })).toBe('ontology.edit.labelRequired');
    expect(termDraftError(termDraft(term()))).toBeNull();
  });
});

describe('ontologyChanges', () => {
  it('gives the label and the description changed, an emptied description as empty', () => {
    const before = { label: 'Zoo', description: 'Animals' };
    expect(ontologyChanges(before, { label: 'Zoo', description: 'Animals' })).toBeNull();
    expect(ontologyChanges({ label: 'Zoo', description: null }, { label: 'Zoo', description: '' })).toBeNull();
    expect(ontologyChanges(before, { label: 'City zoo ', description: '' })).toEqual({ label: 'City zoo', description: '' });
  });
});

describe('importFileError', () => {
  const limits = { formats: ['.ttl', '.owl'], maxBytes: 100 };

  it('says a format not accepted and a file too large before it is sent', () => {
    expect(importFileError({ name: 'zoo.TTL', size: 10 }, limits)).toBeNull();
    expect(importFileError({ name: 'zoo.pdf', size: 10 }, limits)).toBe('unsupported');
    expect(importFileError({ name: 'zoo.owl', size: 101 }, limits)).toBe('tooLarge');
  });

  it('leaves the server to decide while the limits are unknown', () => {
    expect(importFileError({ name: 'zoo.pdf', size: 10 }, null)).toBeNull();
  });
});

describe('typedIri', () => {
  it('takes an IRI typed in full, and nothing else', () => {
    expect(typedIri(' http://www.w3.org/2001/XMLSchema#string ')).toBe('http://www.w3.org/2001/XMLSchema#string');
    expect(typedIri('urn:x:y')).toBe('urn:x:y');
    expect(typedIri('Animal')).toBeNull();
    expect(typedIri('http://e.org/a b')).toBeNull();
  });
});
