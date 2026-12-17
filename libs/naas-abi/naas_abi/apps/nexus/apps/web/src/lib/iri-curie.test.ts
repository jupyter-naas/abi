import { describe, expect, it } from 'vitest';
import { curie, namespacePrefix } from './iri-curie';

describe('curie', () => {
  it('writes well-known namespaces with their prefix', () => {
    expect(curie('http://www.w3.org/2000/01/rdf-schema#label')).toBe('rdfs:label');
    expect(curie('http://www.w3.org/1999/02/22-rdf-syntax-ns#type')).toBe('rdf:type');
    expect(curie('http://ontology.naas.ai/abi/logo')).toBe('abi:logo');
    expect(curie('http://purl.obolibrary.org/obo/BFO_0000171')).toBe('obo:BFO_0000171');
  });

  it('names another namespace by its last path segment, else its domain', () => {
    expect(curie('http://ontology.example.org/mi/code_isin')).toBe('mi:code_isin');
    expect(curie('http://ontology.example.org/logo_path')).toBe('example:logo_path');
    expect(curie('https://example.com/vocab#website')).toBe('vocab:website');
    expect(namespacePrefix('urn:x:')).toBe('urn_x');
  });

  it('keeps an IRI it cannot cut', () => {
    expect(curie('urn:isbn')).toBe('urn:isbn');
    expect(curie('http://example.org/')).toBe('http://example.org/');
  });
});
