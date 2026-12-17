/** An IRI as namespace:id, the way an ontology's prefixes would write it. */

const KNOWN: [namespace: string, prefix: string][] = [
  ['http://www.w3.org/1999/02/22-rdf-syntax-ns#', 'rdf'],
  ['http://www.w3.org/2000/01/rdf-schema#', 'rdfs'],
  ['http://www.w3.org/2002/07/owl#', 'owl'],
  ['http://www.w3.org/2001/XMLSchema#', 'xsd'],
  ['http://www.w3.org/2004/02/skos/core#', 'skos'],
  ['http://purl.org/dc/terms/', 'dcterms'],
  ['http://purl.org/dc/elements/1.1/', 'dc'],
  ['http://xmlns.com/foaf/0.1/', 'foaf'],
  ['http://schema.org/', 'schema'],
  ['https://schema.org/', 'schema'],
  ['http://purl.obolibrary.org/obo/', 'obo'],
  ['https://www.commoncoreontologies.org/', 'cco'],
  ['http://ontology.naas.ai/abi/', 'abi'],
];

function split(iri: string): { namespace: string; id: string } | null {
  const at = Math.max(iri.lastIndexOf('#'), iri.lastIndexOf('/'));
  if (at < 0 || at === iri.length - 1) return null;
  return { namespace: iri.slice(0, at + 1), id: iri.slice(at + 1) };
}

/** A namespace's prefix: a well-known one, else its last path segment, else its domain's name. */
export function namespacePrefix(namespace: string): string {
  const known = KNOWN.find(([ns]) => ns === namespace);
  if (known) return known[1];
  const rest = namespace.replace(/^[a-z][a-z0-9+.-]*:\/\//i, '').replace(/[#/]+$/, '');
  const [host, ...path] = rest.split('/');
  const segment = path.filter(Boolean).pop();
  const labels = (host ?? '').split('.').filter((label) => !/^(www|ontology|ontologies|data|w3id|purl)$/i.test(label));
  const name = segment || (labels.length > 1 ? labels[labels.length - 2] : labels[0]) || 'ns';
  return name.toLowerCase().replace(/[^a-z0-9_-]+/g, '_').replace(/^_+|_+$/g, '') || 'ns';
}

/** `rdfs:label`, `abi:logo`; the IRI itself when it has no namespace to cut. */
export function curie(iri: string): string {
  const parts = split(iri.trim());
  if (!parts) return iri;
  return `${namespacePrefix(parts.namespace)}:${parts.id}`;
}
