/** Pure helpers for the document view (no React). */
import type { Text } from '@/i18n/message';
import { dm } from '../data-text';
import type { ResourceEntry } from '../data-types';

export type DocumentLevel = 'namespace' | 'collection' | 'document';

/** Ids are ``ns/collection/doc`` with the first two segments percent-quoted. */
export function documentLevel(id: string): DocumentLevel {
  const segments = id.split('/').length;
  if (segments <= 1) return 'namespace';
  if (segments === 2) return 'collection';
  return 'document';
}

/** ``operations.projects.nats_probe.researcher`` → lead ``researcher``, context the rest. */
export function namespaceLabel(namespace: string): { lead: string; context: string } {
  const at = namespace.lastIndexOf('.');
  if (at <= 0 || at === namespace.length - 1) return { lead: namespace, context: '' };
  return { lead: namespace.slice(at + 1), context: namespace.slice(0, at) };
}

/** Where a namespace comes from, judged by its module path. */
export function namespaceKind(namespace: string): Text {
  if (namespace.startsWith('naas_abi_core')) return dm('services.document.origins.core');
  if (namespace === 'naas_abi' || namespace.startsWith('naas_abi.')) return dm('services.document.origins.platform');
  if (namespace.startsWith('naas_abi_marketplace')) return dm('services.document.origins.marketplace');
  if (namespace.startsWith('operations.projects.')) return dm('services.document.origins.project');
  const [first] = namespace.split('.');
  // The module's own name, as its path spells it.
  return first ? first.replace(/^\w/, (c) => c.toUpperCase()) : dm('services.document.origins.module');
}

type Purpose = 'agentRuns' | 'agentEvents' | 'agentClaims' | 'jobRuns' | 'checkpoints' | 'writes' | 'values';

const PURPOSES: [RegExp, Purpose][] = [
  [/^agent_runs(_|$)/, 'agentRuns'],
  [/^agent_events(_|$)/, 'agentEvents'],
  [/^agent_claims(_|$)/, 'agentClaims'],
  [/^job_runs(_|$)/, 'jobRuns'],
  [/^langgraph_checkpoints/, 'checkpoints'],
  [/^langgraph_writes/, 'writes'],
  [/^langgraph_(blobs|items|parts)/, 'values'],
];

/** Document checkpointer collections, any schema version (``_v1`` full snapshots,
 * ``_v2`` increments whose values live in the blobs / items / parts collections). */
const CHECKPOINTS = /^langgraph_checkpoints_v\d+$/;
const WRITES = /^langgraph_writes_v\d+$/;

/** The collection an id sits in (a collection's own name for a collection id), decoded. */
export function collectionOf(id: string): string | null {
  const parts = id.split('/');
  return parts.length > 1 ? decodeURIComponent(parts[1]) : null;
}

/** ``checkpoint`` / ``write`` for LangGraph saver documents and collections, else ``null``. */
export function checkpointKind(id: string): 'checkpoint' | 'write' | null {
  const collection = collectionOf(id);
  if (collection === null) return null;
  return CHECKPOINTS.test(collection) ? 'checkpoint' : WRITES.test(collection) ? 'write' : null;
}

/** The group a checkpoint row belongs to: its thread (ids are often long hashes) and agent. */
function threadValues(entry: ResourceEntry) {
  const thread = entry.attributes.thread ?? '';
  const short = thread.length > 18 ? `${thread.slice(0, 12)}…` : thread;
  const agent = entry.attributes.agent ?? '';
  return { thread: short, agent, hasThread: short ? 'true' : 'false', hasAgent: agent ? 'true' : 'false' };
}

export function threadLabel(entry: ResourceEntry): Text {
  return dm('services.document.threadLabel', threadValues(entry));
}

/** The thread and its agent, without the word (a fact labelled Thread). */
export function threadName(entry: ResourceEntry): Text {
  return dm('services.document.threadName', threadValues(entry));
}

/** "Step 3 · loop", or ``null`` when the API sent no step. */
export function checkpointTitle(entry: ResourceEntry): Text | null {
  if (checkpointKind(entry.id) === 'write') {
    return entry.attributes.channel ? dm('services.document.writeTo', { channel: entry.attributes.channel }) : null;
  }
  const step = entry.attributes.step;
  if (step === undefined) return null;
  const source = entry.attributes.source ?? '';
  return dm('services.document.step', { step, source, hasSource: source ? 'true' : 'false' });
}

/** What a well-known collection holds (SDK agents, jobs, checkpoints), or ``null``. */
export function collectionPurpose(name: string): Text | null {
  for (const [pattern, purpose] of PURPOSES) if (pattern.test(name)) return dm(`services.document.purposes.${purpose}`);
  return null;
}

export type FieldValue = string | number | boolean | null;

/** A document entry's top-level values (``attributes.fields``), or ``{}``. */
export function documentFields(entry: ResourceEntry): Record<string, FieldValue> {
  const raw = entry.attributes.fields;
  if (!raw) return {};
  try {
    const value = JSON.parse(raw) as unknown;
    return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, FieldValue>) : {};
  } catch {
    return {};
  }
}

const PREFERRED = ['title', 'name', 'label', 'status', 'state', 'type', 'kind', 'email', 'agent', 'module', 'thread_id'];

/**
 * Up to ``max`` keys worth a column: present in at least half the documents
 * (and in two or more), the telling ones (names, states) first.
 */
export function deriveColumnKeys(entries: ResourceEntry[], max = 3): string[] {
  const docs = entries.filter((e) => e.kind === 'item').map(documentFields);
  if (docs.length < 2) return [];
  const counts = new Map<string, number>();
  for (const fields of docs) {
    for (const [key, value] of Object.entries(fields)) {
      if (value !== null && value !== '') counts.set(key, (counts.get(key) ?? 0) + 1);
    }
  }
  const common = [...counts.entries()].filter(([, n]) => n >= Math.max(2, docs.length / 2));
  const rank = (key: string) => {
    const at = PREFERRED.indexOf(key.toLowerCase());
    return at >= 0 ? at : PREFERRED.length;
  };
  return common
    .sort((a, b) => rank(a[0]) - rank(b[0]) || b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, max)
    .map(([key]) => key);
}

/** An error to show, or ``null`` when ``text`` can be saved as a document. */
export function validateDocument(text: string): Text | null {
  if (!text.trim()) return dm('services.document.validation.empty', { example: '{"name": "…"}' });
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (error) {
    // The parser's own message (the browser's language), after ours.
    return dm('services.document.validation.notJson', { error: error instanceof Error ? error.message : String(error) });
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    return dm('services.document.validation.notObject', { braces: '{…}' });
  }
  const tag = (value as Record<string, unknown>).$t;
  if (tag !== undefined && Object.keys(value as object).length === 2 && '$v' in (value as object)) {
    return dm('services.document.validation.tagged');
  }
  return null;
}

export function validateDocumentId(name: string): Text | null {
  if (name !== name.trim()) return dm('services.document.validation.spaces');
  if (name.includes('\u0000')) return dm('services.document.validation.nul');
  return null;
}

export const DOCUMENT_TEMPLATE = '{\n  "name": "",\n  "status": "draft"\n}\n';

/** A collection's declared fields and unique groups (``spec`` attribute). */
export interface CollectionSpecView {
  fields: { name: string; type: string; indexed: boolean; unique: boolean }[];
  unique_together: string[][];
}

export function collectionSpec(entry: { attributes: Record<string, string> }): CollectionSpecView | null {
  try {
    const value = JSON.parse(entry.attributes.spec ?? '') as CollectionSpecView;
    return Array.isArray(value.fields) ? { fields: value.fields, unique_together: value.unique_together ?? [] } : null;
  } catch {
    return null;
  }
}

/** One line per declared field ("email: string, unique") and unique group. */
export function describeSpec(spec: CollectionSpecView): Text[] {
  const lines = spec.fields.map((f) =>
    dm('services.document.specField', {
      name: f.name,
      type: f.type,
      unique: f.unique ? 'true' : 'false',
      indexed: f.indexed ? 'true' : 'false',
    }),
  );
  return [...lines, ...spec.unique_together.map((group) => dm('services.document.specUnique', { fields: group.join(' + ') }))];
}
