/**
 * An instance's relationships, as its page lists them: outgoing (it is the subject) and
 * incoming (it is the object), each grouped by property, a property's instances under it.
 */
import type { InstanceRelation } from './graph-query/client';
import type { SaveValue } from './instance-page-draft';

export interface RelatedInstance {
  uri: string;
  label: string;
}

export interface RelationGroup {
  /** The property's IRI and its label. */
  uri: string;
  label: string;
  instances: RelatedInstance[];
}

const localName = (iri: string) => iri.split(/[#/]/).filter(Boolean).pop() || iri;
const byLabel = (a: { label: string; uri: string }, b: { label: string; uri: string }) =>
  a.label.localeCompare(b.label, undefined, { sensitivity: 'base', numeric: true }) || a.uri.localeCompare(b.uri);

function group(relations: InstanceRelation[]): RelationGroup[] {
  const groups = new Map<string, { label: string; instances: Map<string, string> }>();
  for (const relation of relations) {
    if (!relation.predicate_uri || !relation.other_uri) continue;
    const found = groups.get(relation.predicate_uri) ?? { label: relation.predicate_label || localName(relation.predicate_uri), instances: new Map() };
    if (!found.instances.get(relation.other_uri)) found.instances.set(relation.other_uri, relation.other_label || localName(relation.other_uri));
    groups.set(relation.predicate_uri, found);
  }
  return [...groups.entries()]
    .map(([uri, { label, instances }]) => ({
      uri,
      label,
      instances: [...instances.entries()].map(([other, otherLabel]) => ({ uri: other, label: otherLabel })).sort(byLabel),
    }))
    .sort(byLabel);
}

/** Outgoing and incoming relationships, by property name, then by instance name; one link listed once. */
export function groupRelations(relations: InstanceRelation[]): { outgoing: RelationGroup[]; incoming: RelationGroup[] } {
  return {
    outgoing: group(relations.filter((relation) => relation.role === 'domain')),
    incoming: group(relations.filter((relation) => relation.role === 'range')),
  };
}

export type RelationDirection = 'outgoing' | 'incoming';

/** The instances of each relationship as edited, by `relationKey`; one absent keeps those read. */
export type RelationsDraft = Record<string, string[]>;

export const relationKey = (direction: RelationDirection, predicate: string) => `${direction}|${predicate}`;

/** A relationship's instances as the draft has them. */
export function draftTargets(group: RelationGroup, direction: RelationDirection, draft: RelationsDraft): string[] {
  const key = relationKey(direction, group.uri);
  return key in draft ? draft[key] : group.instances.map((item) => item.uri);
}

/** What saving removes and inserts for the relationships: the links dropped, the links added. */
export function relationChanges(
  groups: { outgoing: RelationGroup[]; incoming: RelationGroup[] },
  draft: RelationsDraft,
): { remove: SaveValue[]; add: SaveValue[] } {
  const remove: SaveValue[] = [];
  const add: SaveValue[] = [];
  for (const direction of ['outgoing', 'incoming'] as const) {
    const side = direction === 'outgoing' ? 'out' : 'in';
    for (const group of groups[direction]) {
      const before = group.instances.map((item) => item.uri);
      const after = draftTargets(group, direction, draft).filter(Boolean);
      for (const uri of new Set(before)) if (!after.includes(uri)) remove.push({ predicate_uri: group.uri, value: uri, kind: 'iri', direction: side });
      for (const uri of new Set(after)) if (!before.includes(uri)) add.push({ predicate_uri: group.uri, value: uri, kind: 'iri', direction: side });
    }
  }
  return { remove, add };
}
