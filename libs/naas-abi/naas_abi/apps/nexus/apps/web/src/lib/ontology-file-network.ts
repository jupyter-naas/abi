import type { GraphEdge, GraphNode } from '../stores/knowledge-graph';
import { BFO_BUCKET_DEFS } from './bfo-buckets';
import { bfoBucketResolver, classHierarchyIndex } from './detail-network';
import { termKey } from './ontology-context';
import type { DashboardRestriction } from './ontology-dashboard';
import { dictionaryKindLabel, type DictionaryTerm } from './ontology-dictionary-tree';
import { msg, translate, type Text } from '@/i18n/message';

/** One process slice consolidated into a module ontology, as the API reports it. */
export type ProcessSlice = {
  id: string; name: string; path: string; classes: string[];
  restrictions: Array<{ subject: string; property: string; target: string }>;
};
export type FileNetwork = { nodes: GraphNode[]; edges: GraphEdge[] };
/** Which declarations the 7 buckets view draws. Restrictions are on unless turned off. */
export type FileNetworkRelations = { restrictions?: boolean; properties?: boolean };

const sliceKey = (subject: string, property: string, target: string) => JSON.stringify([subject, property, target]);

/**
 * The classes of one ontology file and the restrictions it states, for the BFO
 * 7 buckets layout. With processes selected, only what those slices state is
 * kept: their classes and their restrictions. Without, every class the file
 * declares is a card, restricted or not. `text` writes the cards' kinds in the page's language (the
 * component's `useText()`).
 */
export function buildFileNetwork(
  fileTerms: DictionaryTerm[], restrictions: DashboardRestriction[], allTerms: DictionaryTerm[],
  slices: ProcessSlice[] = [], selected: ReadonlySet<string> = new Set(),
  relations: FileNetworkRelations = {},
  text: (value: Text) => string = translate,
): FileNetwork {
  const chosen = slices.filter(slice => selected.has(slice.id));
  const allowed = chosen.length ? new Set(chosen.flatMap(slice => slice.restrictions.map(item => sliceKey(item.subject, item.property, item.target)))) : null;
  const kept = allowed ? restrictions.filter(item => allowed.has(sliceKey(item.subject.id, item.property.id, item.target.id))) : restrictions;
  const resolve = bfoBucketResolver(allTerms, { entityFallback: true });
  const declared = new Map(allTerms.filter(term => term.type === 'entity').map(term => [term.id, term]));
  const hierarchyOf = classHierarchyIndex(allTerms);
  const nodes = new Map<string, GraphNode>();
  const addNode = (id: string, name: string, link?: DashboardRestriction['target']): string => {
    const term = declared.get(id);
    const key = termKey({ id, name, type: 'entity' });
    if (!nodes.has(key)) {
      const bucket = resolve(id);
      nodes.set(key, {
        id: key, label: term?.name || name,
        type: BFO_BUCKET_DEFS.find(def => def.uri === bucket)?.type || 'Unknown',
        properties: {
          iri: id, term_type: 'entity', kind: text(term ? dictionaryKindLabel('entity') : msg('ontology.fileNetwork.referencedTerm')),
          definition: term?.description || '', bfo_parent_iri: bucket, source_files: term?.sources || [], is_primary: false,
          ...hierarchyOf(id, link),
        },
      });
    }
    return key;
  };
  const cards = chosen.length
    ? chosen.flatMap(slice => slice.classes).map(id => declared.get(id)).filter((term): term is DictionaryTerm => Boolean(term))
    : fileTerms.filter(term => term.type === 'entity');
  for (const term of cards) addNode(term.id, term.name);
  const showRestrictions = relations.restrictions !== false;
  const edges: GraphEdge[] = showRestrictions ? kept.map(item => {
    const source = addNode(item.subject.id, item.subject.name);
    const target = addNode(item.target.id, item.target.name, item.target);
    return {
      id: item.key, source, target, type: item.property.name, label: item.property.name,
      properties: { relation_kind: 'restriction', property_iri: item.property.id, declaration: 'restriction', constraint: item.constraint, source_files: item.sources },
    };
  }) : [];
  if (relations.properties) {
    const drawn = new Set(cards.map(term => term.id));
    for (const property of fileTerms.filter(term => term.type === 'relationship')) {
      for (const domain of property.domain || []) {
        if (chosen.length && !drawn.has(domain.id)) continue;
        for (const range of property.range || []) {
          const source = addNode(domain.id, domain.name);
          const target = addNode(range.id, range.name);
          edges.push({
            id: `property:${property.id}:${domain.id}:${range.id}`,
            source, target, type: property.name, label: property.name,
            properties: { relation_kind: 'object_property', property_iri: property.id, declaration: 'domain / range', source_files: property.sources || [] },
          });
        }
      }
    }
  }
  return { nodes: [...nodes.values()], edges };
}

/** Extra lines the Properties menu asks the 7 buckets view to draw, in the page's language (`text`). */
export function presentFileNetwork(network: FileNetwork, fields: readonly string[], text: (value: Text) => string = translate): FileNetwork {
  if (!fields.length) return network;
  const show = new Set(fields);
  return {
    nodes: network.nodes.map((node) => {
      const detail = nodeDetail(node, show, text);
      return detail ? { ...node, properties: { ...node.properties, detail } } : node;
    }),
    edges: network.edges.map((edge) => {
      const constraint = show.has('constraint') && typeof edge.properties?.constraint === 'string' ? edge.properties.constraint : '';
      if (!constraint) return edge;
      const label = edge.label ? `${edge.label} · ${constraint}` : constraint;
      return { ...edge, label };
    }),
  };
}

function nodeDetail(node: GraphNode, show: Set<string>, text: (value: Text) => string): string {
  const props = node.properties ?? {};
  const parts: string[] = [];
  if (show.has('type') && typeof props.kind === 'string' && props.kind) parts.push(props.kind);
  if (show.has('bucket') && node.type && node.type !== 'Unknown') parts.push(node.type);
  if (show.has('definition') && typeof props.definition === 'string' && props.definition) parts.push(props.definition);
  if (show.has('iri') && typeof props.iri === 'string' && props.iri) parts.push(props.iri);
  if (show.has('subClassOf') && Array.isArray(props.ancestor_iris) && props.ancestor_iris.length) {
    parts.push(text(msg('ontology.fileNetwork.superclasses', { count: props.ancestor_iris.length })));
  }
  return parts.join(' · ');
}
