import { BFO_BUCKET_BY_TYPE, BFO_BUCKET_BY_URI, BFO_BUCKET_DEFS, getBfoBucket } from './bfo-buckets';
import { dictionaryKindLabel, type DictionaryTerm } from './ontology-dictionary-tree';
import { msg, type Message } from '@/i18n/message';

/** The type of the bucket of classes no BFO bucket was resolved for. */
const UNKNOWN = BFO_BUCKET_BY_TYPE.Unknown.type;

/** The seven BFO columns used in Nexus graphs (excludes Entity and Unknown). */
export const BFO_SEVEN_BUCKETS = BFO_BUCKET_DEFS.filter(
  (bucket) => bucket.type !== 'Entity' && bucket.type !== UNKNOWN,
);

export type OntologyGapReason = 'label' | 'definition' | 'example' | 'bfoBucket';

export type OntologyGapItem = {
  term: DictionaryTerm;
  kindLabel: Message;
  reasons: OntologyGapReason[];
};

export type TypologyBarSegment = {
  key: string;
  /** The bucket's question ("Who"), a catalog message. */
  label: Message;
  count: number;
  color: string;
  border: string;
};

export type ClassBfoBucketBar = TypologyBarSegment & { share: number; pctOfTotal: number | null };

export type ClassBfoBucketBars = {
  total: number;
  unknown: ClassBfoBucketBar;
  /** The seven BFO buckets, always present (count may be 0). */
  buckets: ClassBfoBucketBar[];
};

export const ONTOLOGY_GAP_QUICK_FILTERS: OntologyGapReason[] = ['label', 'definition', 'example', 'bfoBucket'];

/** A gap's name as the quick filters show it ("Label", "BFO 7B"): a catalog message. */
export function ontologyGapReasonLabel(reason: OntologyGapReason): Message {
  return msg(`ontology.hierarchyQuality.gaps.${reason}`);
}

function hasLiteral(term: DictionaryTerm, path: string, key: 'label' | 'definition' | 'example') {
  return Boolean(term.metadata?.[key]?.includes(path));
}

function missingBfoBucket(term: DictionaryTerm) {
  if (term.type !== 'entity') return false;
  const bucket = getBfoBucket(term.bfoBucket || undefined);
  return !bucket || bucket.type === UNKNOWN;
}

/** Terms in this file that still need label, definition, example and/or a BFO bucket (classes). */
export function ontologyGapItems(terms: DictionaryTerm[], path: string): OntologyGapItem[] {
  const items: OntologyGapItem[] = [];
  for (const term of terms) {
    const reasons: OntologyGapReason[] = [];
    if (!hasLiteral(term, path, 'label')) reasons.push('label');
    if (!hasLiteral(term, path, 'definition')) reasons.push('definition');
    if (!hasLiteral(term, path, 'example')) reasons.push('example');
    if (missingBfoBucket(term)) reasons.push('bfoBucket');
    if (!reasons.length) continue;
    items.push({ term, kindLabel: dictionaryKindLabel(term.type), reasons });
  }
  return items.sort((a, b) => a.term.name.localeCompare(b.term.name) || a.term.id.localeCompare(b.term.id));
}

/** How many gap rows cite each reason (one term can increment several). */
export function ontologyGapReasonCounts(items: OntologyGapItem[]): Record<OntologyGapReason, number> {
  const counts: Record<OntologyGapReason, number> = { label: 0, definition: 0, example: 0, bfoBucket: 0 };
  for (const item of items) {
    for (const reason of item.reasons) counts[reason] += 1;
  }
  return counts;
}

/** When ``active`` is empty, every gap row is kept; otherwise rows matching any selected reason. */
export function filterOntologyGapItems(items: OntologyGapItem[], active: OntologyGapReason[]): OntologyGapItem[] {
  if (!active.length) return items;
  const wanted = new Set(active);
  return items.filter((item) => item.reasons.some((reason) => wanted.has(reason)));
}

const UNKNOWN_SEGMENT: TypologyBarSegment = {
  key: UNKNOWN,
  label: BFO_BUCKET_BY_TYPE.Unknown.label,
  count: 0,
  color: BFO_BUCKET_BY_TYPE.Unknown.color,
  border: BFO_BUCKET_BY_TYPE.Unknown.border,
};

function bucketRows(
  counts: Map<string, number>,
  total: number,
): { unknown: ClassBfoBucketBar; buckets: ClassBfoBucketBar[] } {
  const unknownRow: TypologyBarSegment = { ...UNKNOWN_SEGMENT, count: counts.get(UNKNOWN) || 0 };
  const bucketRowsList: TypologyBarSegment[] = BFO_SEVEN_BUCKETS.map((bucket) => ({
    key: bucket.type,
    label: bucket.label,
    count: counts.get(bucket.type) || 0,
    color: bucket.color,
    border: bucket.border,
  }));
  const max = Math.max(1, unknownRow.count, ...bucketRowsList.map((row) => row.count));
  const withShare = (row: TypologyBarSegment): ClassBfoBucketBar => ({
    ...row,
    share: row.count / max,
    pctOfTotal: total > 0 ? row.count / total : null,
  });
  const buckets = bucketRowsList.map(withShare);
  buckets.sort((a, b) => b.count - a.count || a.key.localeCompare(b.key));
  return { unknown: withShare(unknownRow), buckets };
}

/** Unknown first (when &gt; 0), then seven BFO buckets by descending count (zeros last). */
export function ontologyClassBfoBucketBars(terms: DictionaryTerm[]): ClassBfoBucketBars {
  const classes = terms.filter((term) => term.type === 'entity');
  const total = classes.length;
  const counts = new Map<string, number>();
  for (const bucket of BFO_SEVEN_BUCKETS) counts.set(bucket.type, 0);
  counts.set(UNKNOWN, 0);
  for (const term of classes) {
    const bucketType = getBfoBucket(term.bfoBucket || undefined)?.type ?? UNKNOWN;
    const key = BFO_SEVEN_BUCKETS.some((bucket) => bucket.type === bucketType) ? bucketType : UNKNOWN;
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  const { unknown, buckets } = bucketRows(counts, total);
  return { total, unknown, buckets };
}

function classBucketKey(term: DictionaryTerm): string {
  const bucketType = getBfoBucket(term.bfoBucket || undefined)?.type ?? UNKNOWN;
  return BFO_SEVEN_BUCKETS.some((bucket) => bucket.type === bucketType) ? bucketType : UNKNOWN;
}

/** Classes in this ontology file that fall under a BFO bar (`bar.key`, including `Unknown`). */
export function classesInBfoBucket(terms: DictionaryTerm[], bucketKey: string): DictionaryTerm[] {
  return terms
    .filter((term) => term.type === 'entity' && classBucketKey(term) === bucketKey)
    .sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
}

/** The classes a bucket's detail lists at a time; the next ones come as the list is scrolled to its end. */
export const BUCKET_DETAIL_PAGE = 100;

/** A bucket's classes whose name or IRI holds every word of the search (case and accents ignored). */
export function searchBucketClasses(members: DictionaryTerm[], search: string): DictionaryTerm[] {
  const fold = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
  const words = fold(search).split(/\s+/).filter(Boolean);
  if (!words.length) return members;
  return members.filter((term) => {
    const text = fold(`${term.name} ${term.id}`);
    return words.every((word) => text.includes(word));
  });
}

function termLabel(id: string, terms: DictionaryTerm[]): string {
  return terms.find((term) => term.id === id)?.name || id.split(/[#/]/).pop() || id;
}

/**
 * Subclass-of chain that places a class in its BFO bucket: direct parents, then
 * imported ancestors the server resolved (``bfoAncestors``), else a short parent walk.
 */
export function bfoBucketSubclassChain(term: DictionaryTerm, allTerms: DictionaryTerm[]): string {
  const chain: string[] = [];
  const seen = new Set<string>();
  const push = (label: string) => {
    if (seen.has(label)) return;
    seen.add(label);
    chain.push(label);
  };
  for (const parent of term.parents || []) push(parent.name);
  if (term.bfoAncestors?.length) {
    for (const iri of term.bfoAncestors) push(termLabel(iri, allTerms));
  } else {
    const byId = new Map(allTerms.filter((item) => item.type === 'entity').map((item) => [item.id, item]));
    const visited = new Set<string>([term.id]);
    const queue = [...(term.parents || []).map((parent) => parent.id)];
    while (queue.length) {
      const id = queue.shift()!;
      if (visited.has(id)) continue;
      visited.add(id);
      push(termLabel(id, allTerms));
      const ancestor = byId.get(id);
      const bucket = getBfoBucket(ancestor?.bfoBucket || undefined) || BFO_BUCKET_BY_URI[id];
      if (bucket && bucket.type !== 'Entity') break;
      for (const parent of ancestor?.parents || []) queue.push(parent.id);
    }
  }
  if (!chain.length) {
    const own = getBfoBucket(term.bfoBucket || undefined);
    if (own && own.type !== 'Entity' && own.type !== UNKNOWN) push(term.name);
  }
  return chain.join(' › ') || '—';
}