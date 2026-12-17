import type { GraphEdge, GraphNode } from '@/stores/knowledge-graph';
import { BFO_BUCKET_BY_URI } from './bfo-buckets';
import { ontologyConnections, termConnections, termKey, type TermRef } from './ontology-context';
import type { DictionaryLink, DictionaryTerm } from './ontology-dictionary-tree';

export type InstanceRelation = {
  role: 'domain' | 'range';
  predicate_uri: string;
  predicate_label: string;
  other_uri: string;
  other_label: string;
};

function compactUri(uri: string) {
  if (!uri) return '';
  for (const sep of ['#', '/']) {
    if (uri.includes(sep)) {
      const tail = uri.split(sep).pop();
      if (tail) return tail;
    }
  }
  return uri;
}

function addNode(nodes: Map<string, GraphNode>, id: string, label: string, type: string, extra: Record<string, unknown> = {}) {
  if (!nodes.has(id)) {
    nodes.set(id, { id, label: label || compactUri(id), type, properties: extra });
  }
  return id;
}

/** Domain links only. Range rows are the inverse view of someone else's connection. */
export function instanceDomainRelations(relations: InstanceRelation[]) {
  return relations.filter(relation => relation.role === 'domain');
}

export function instanceDomainRelationsKey(relations: InstanceRelation[]) {
  return instanceDomainRelations(relations)
    .map(relation => [relation.predicate_uri, relation.predicate_label, relation.other_uri, relation.other_label].join('\0'))
    .join('\n');
}

/** Ego graph used by the instance Network tab. Stable for identical payloads. */
export function instanceDomainGraph(
  center: { uri: string; label: string; class_label?: string },
  relations: InstanceRelation[],
) {
  return instanceEgoGraph(center, instanceDomainRelations(relations));
}

/** Current instance plus every neighbour already present on the connections payload. */
export function instanceEgoGraph(
  center: { uri: string; label: string; class_label?: string },
  relations: InstanceRelation[],
) {
  const nodes = new Map<string, GraphNode>();
  const rootId = addNode(nodes, center.uri, center.label, center.class_label || 'Resource', {
    uri: center.uri,
    is_primary: true,
  });
  const edges: GraphEdge[] = [];
  for (const relation of relations) {
    if (!relation.other_uri || relation.other_uri === rootId) continue;
    addNode(nodes, relation.other_uri, relation.other_label, 'Resource', { uri: relation.other_uri });
    const source = relation.role === 'range' ? relation.other_uri : rootId;
    const target = relation.role === 'range' ? rootId : relation.other_uri;
    edges.push({
      id: JSON.stringify([source, relation.predicate_uri, target, relation.role]),
      source,
      target,
      type: relation.predicate_uri,
      label: relation.predicate_label || compactUri(relation.predicate_uri),
    });
  }
  return { rootId, nodes: [...nodes.values()], edges };
}

/**
 * The BFO bucket class a term falls under: the nearest of the seven bucket
 * classes up its parents, so the network can place it in its BFO zone.
 */
export function termBfoBucketIri(id: string, terms: DictionaryTerm[]): string | undefined {
  return bfoBucketResolver(terms)(id);
}

/**
 * Server-resolved buckets by IRI: each declared term's own, plus those the
 * server attached to links pointing at classes outside the workspace files
 * (a CCO parent, a restriction target). A declared term's own value wins.
 */
export function serverBfoBuckets(terms: DictionaryTerm[]): Map<string, string> {
  const buckets = new Map<string, string>();
  const links = (term: DictionaryTerm) => [
    ...(term.parents || []), ...(term.equivalents || []), ...(term.domain || []), ...(term.range || []),
    ...(term.relations || []).map(relation => relation.target as DictionaryLink),
  ];
  for (const term of terms) for (const link of links(term)) if (link.bfoBucket) buckets.set(link.id, link.bfoBucket);
  for (const term of terms) if (term.bfoBucket) buckets.set(term.id, term.bfoBucket);
  return buckets;
}

/** Build the parent/bucket indexes once, then classify any number of terms. */
export function bfoBucketResolver(
  terms: DictionaryTerm[],
  { entityFallback = false }: { entityFallback?: boolean } = {},
): (id: string) => string | undefined {
  const parentsOf = new Map<string, string[]>();
  const resolvedOf = serverBfoBuckets(terms);
  for (const term of terms) {
    if (term.type !== 'entity' && term.type !== 'individual') continue;
    // Up through superclasses and equivalent classes alike: `abi:Quality ≡ bfo:Quality`.
    const up = [...(term.parents || []), ...(term.equivalents || [])].map(link => link.id);
    parentsOf.set(term.id, [...(parentsOf.get(term.id) || []), ...up]);
  }
  return (id: string) => {
    const queue = [id];
    const seen = new Set(queue);
    let entity: string | undefined;
    for (let i = 0; i < queue.length; i++) {
      const current = queue[i];
      // Resolved server-side through imports the dictionary does not carry.
      for (const bucket of [BFO_BUCKET_BY_URI[current], BFO_BUCKET_BY_URI[resolvedOf.get(current) || '']]) {
        if (!bucket) continue;
        if (bucket.type !== 'Entity') return bucket.uri;
        entity = bucket.uri;
      }
      for (const parent of parentsOf.get(current) || []) {
        if (!seen.has(parent)) { seen.add(parent); queue.push(parent); }
      }
    }
    return entityFallback ? entity : undefined;
  };
}

/**
 * Where a class sits in the hierarchy, for the BFO zones: its superclasses
 * nearest first (dictionary parents, then those the server resolved through
 * imports) and its equivalent classes. Built once, then asked per class.
 */
export function classHierarchyIndex(terms: DictionaryTerm[]) {
  const classes = new Map<string, DictionaryTerm>();
  for (const term of terms) if (term.type === 'entity' && !classes.has(term.id)) classes.set(term.id, term);
  return (id: string, link?: { bfoAncestors?: string[] }) => {
    const ancestors: string[] = [];
    const seen = new Set([id]);
    const queue = [id];
    for (let i = 0; i < queue.length; i++) {
      for (const parent of classes.get(queue[i])?.parents || []) {
        if (seen.has(parent.id)) continue;
        seen.add(parent.id); ancestors.push(parent.id); queue.push(parent.id);
      }
    }
    for (const iri of classes.get(id)?.bfoAncestors || link?.bfoAncestors || []) if (!seen.has(iri)) { seen.add(iri); ancestors.push(iri); }
    return { ancestor_iris: ancestors, equivalent_iris: (classes.get(id)?.equivalents || []).map(link => link.id) };
  };
}

/** Focused term plus immediate incoming and outgoing ontology connections. */
export function termEgoGraph(term: DictionaryTerm, terms: DictionaryTerm[]) {
  const related = termConnections(term, ontologyConnections(terms));
  const connections = related.incoming.length ? related.incoming : related.outgoing;
  const nodes = new Map<string, GraphNode>();
  const add = (ref: TermRef, primary = false) => {
    const loaded = terms.find(item => item.id === ref.id && (!ref.type || item.type === ref.type));
    const type = loaded?.type || ref.type;
    const bucket = type === 'entity' || type === 'individual' ? termBfoBucketIri(ref.id, terms) : undefined;
    return addNode(nodes, termKey(loaded || ref), loaded?.name || ref.name, type || 'Resource', {
      iri: ref.id,
      term_type: type,
      is_primary: primary,
      ...(bucket ? { bfo_parent_iri: bucket } : {}),
    });
  };
  const rootId = add(term, true);
  const edges: GraphEdge[] = connections.map(edge => ({
    id: edge.key,
    source: add(edge.from),
    target: add(edge.to),
    type: edge.label,
    label: edge.label,
    properties: { kind: edge.kind },
  }));
  return { rootId, nodes: [...nodes.values()], edges };
}
