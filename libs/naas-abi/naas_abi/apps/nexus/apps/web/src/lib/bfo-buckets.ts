import { msg, type Message, type Text } from '@/i18n/message';

/**
 * A BFO bucket: its type (the key the code compares: `BFO_BUCKET_BY_TYPE`), its colours, and what the
 * views show of it, as catalog messages (`shell.sidebar.ontology.bfo`, in the root catalog because the
 * shell's sidebar shows the buckets too): `name` ("Process", "Information"), `label` (its question,
 * "What") and `description`. Show them with `useText()`, or `bfoBucketName` / `bfoBucketTag`.
 */
export interface BfoBucketDef {
  uri: string;
  type: string;
  name: Message;
  label: Message;
  description: Message;
  color: string;
  border: string;
}

type BucketKey = 'material' | 'process' | 'temporal' | 'site' | 'quality' | 'realizable' | 'information' | 'entity' | 'unknown';

function bucket(uri: string, type: string, key: BucketKey, color: string, border: string): BfoBucketDef {
  return {
    uri, type, color, border,
    name: msg(`shell.sidebar.ontology.bfo.${key}.name`),
    label: msg(`shell.sidebar.ontology.bfo.${key}.question`),
    description: msg(`shell.sidebar.ontology.bfo.${key}.description`),
  };
}

export const BFO_BUCKET_DEFS: BfoBucketDef[] = [
  bucket('http://purl.obolibrary.org/obo/BFO_0000040', 'Material Entity', 'material', '#3b82f6', '#2563eb'),
  bucket('http://purl.obolibrary.org/obo/BFO_0000015', 'Process', 'process', '#22c55e', '#16a34a'),
  bucket('http://purl.obolibrary.org/obo/BFO_0000008', 'Temporal Region', 'temporal', '#a855f7', '#9333ea'),
  bucket('http://purl.obolibrary.org/obo/BFO_0000029', 'Site', 'site', '#f97316', '#ea580c'),
  bucket('http://purl.obolibrary.org/obo/BFO_0000019', 'Quality', 'quality', '#ec4899', '#db2777'),
  bucket('http://purl.obolibrary.org/obo/BFO_0000017', 'Realizable', 'realizable', '#eab308', '#ca8a04'),
  bucket('http://purl.obolibrary.org/obo/BFO_0000031', 'GDC', 'information', '#06b6d4', '#0891b2'),
  bucket('http://purl.obolibrary.org/obo/BFO_0000001', 'Entity', 'entity', '#6b7280', '#4b5563'),
  bucket('', 'Unknown', 'unknown', '#9ca3af', '#6b7280'),
];

/**
 * Continuant fiat boundaries (fiat point, line, surface) are no site in BFO,
 * yet they answer WHERE: abi:GeospatialPosition is a fiat point. The 7 buckets
 * file them under Site, as the BFO validator exempts them from the bucket rule.
 */
export const FIAT_BOUNDARY_URIS = ['BFO_0000140', 'BFO_0000142', 'BFO_0000146', 'BFO_0000147']
  .map(id => `http://purl.obolibrary.org/obo/${id}`);

export const BFO_BUCKET_BY_URI: Record<string, BfoBucketDef> = Object.fromEntries([
  ...BFO_BUCKET_DEFS.filter((d) => d.uri).map((d) => [d.uri, d] as const),
  ...FIAT_BOUNDARY_URIS.map(uri => [uri, BFO_BUCKET_DEFS.find(d => d.type === 'Site')!] as const),
]);

export const BFO_BUCKET_BY_TYPE: Record<string, BfoBucketDef> = Object.fromEntries(
  BFO_BUCKET_DEFS.map((d) => [d.type, d])
);

export function getBfoBucket(uri: string | undefined): BfoBucketDef | null {
  if (!uri) return null;
  return BFO_BUCKET_BY_URI[uri] ?? null;
}

/** Buckets named alone, without their question: Entity and Unknown. */
const NAME_ONLY = new Set(['Entity', 'Unknown']);

/**
 * A bucket's name with its question, as the charts show it: "Process (What)", "Information (How we
 * know)"; Unknown and Entity alone. `text` is the component's `useText()`.
 */
export function bfoBucketName(bucket: Pick<BfoBucketDef, 'type' | 'name' | 'label'>, text: (value: Text) => string): string {
  const name = text(bucket.name);
  return NAME_ONLY.has(bucket.type) ? name : text(msg('shell.sidebar.ontology.bfo.bucketName', { name, question: text(bucket.label) }));
}

/** A bucket as the sidebar tags it: "What · Process"; Unknown and Entity alone. */
export function bfoBucketTag(bucket: Pick<BfoBucketDef, 'type' | 'name' | 'label'>, text: (value: Text) => string): string {
  const name = text(bucket.name);
  return NAME_ONLY.has(bucket.type) ? name : text(msg('shell.sidebar.ontology.bfo.bucketTag', { name, question: text(bucket.label) }));
}
