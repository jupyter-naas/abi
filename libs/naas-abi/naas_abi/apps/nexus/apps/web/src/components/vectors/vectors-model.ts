/**
 * Vectors, pure: the figures, the placement, a stored vector's fields, the search form's checks
 * and the new collection's. The views are `vectors-dashboard.tsx` and `vector-collection-page.tsx`.
 */
import type { VectorCollection, VectorDocument, VectorSearchMode, VectorSearchQuery } from './vectors-types';

const COUNT = new Intl.NumberFormat('en-US');

/** "1,200" (a count), "—" when unknown. */
export function formatCount(value: number | null | undefined): string {
  return typeof value === 'number' && Number.isFinite(value) ? COUNT.format(value) : '—';
}

/** "1 collection", "1,200 vectors". */
export function plural(count: number, one: string, many: string = `${one}s`): string {
  return `${COUNT.format(count)} ${count === 1 ? one : many}`;
}

/**
 * Where a collection is placed, as a workspace sees it: its own ("This workspace"), the
 * platform's (or an organization's: placed in no workspace), or another workspace's (Platform
 * Settings lists those; a workspace never shows one).
 */
export function placementLabel(collection: Pick<VectorCollection, 'workspace_id'>, workspaceId: string | null): string {
  if (!collection.workspace_id) return 'Platform';
  if (workspaceId && collection.workspace_id === workspaceId) return 'This workspace';
  return `Workspace ${collection.workspace_id}`;
}

/**
 * Where a collection is placed, as Platform Settings says it: the workspace's name (its id when
 * the name is unknown), or "Platform" for one placed in no workspace.
 */
export function platformPlacementLabel(collection: Pick<VectorCollection, 'workspace_id' | 'workspace_name'>): string {
  if (!collection.workspace_id) return 'Platform';
  return collection.workspace_name?.trim() || `Workspace ${collection.workspace_id}`;
}

/** "384 dimensions · cosine" (a card's line); what is unknown is left out. */
export function collectionSubtitle(collection: Pick<VectorCollection, 'dimension' | 'distance'>): string {
  const parts: string[] = [];
  if (collection.dimension !== null && collection.dimension !== undefined)
    parts.push(plural(collection.dimension, 'dimension'));
  if (collection.distance) parts.push(collection.distance);
  return parts.join(' · ');
}

/** The collections whose name, distance or placement holds every word of the search. */
export function filterCollections<T extends VectorCollection>(collections: T[], query: string): T[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return collections;
  return collections.filter((c) => {
    const text = [c.name, c.distance ?? ''].join(' ').toLowerCase();
    return words.every((word) => text.includes(word));
  });
}

/** A stored vector's fields: the keys of its payloads and of its metadata, each A to Z. */
export interface DocumentFields {
  payload: string[];
  metadata: string[];
}

export function documentFields(documents: Pick<VectorDocument, 'payload' | 'metadata'>[]): DocumentFields {
  const payload = new Set<string>();
  const metadata = new Set<string>();
  for (const document of documents) {
    for (const key of Object.keys(document.payload ?? {})) payload.add(key);
    for (const key of Object.keys(document.metadata ?? {})) metadata.add(key);
  }
  const sorted = (keys: Set<string>) => [...keys].sort((a, b) => a.localeCompare(b));
  return { payload: sorted(payload), metadata: sorted(metadata) };
}

/** How many field names the documents carry, payload and metadata together (a name once). */
export function fieldCount(fields: DocumentFields): number {
  return new Set([...fields.payload, ...fields.metadata]).size;
}

/** A value as one line of text: what a cell shows, sorts, filters and exports; null is ''. */
export function cellText(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return JSON.stringify(value);
}

/** Search results' scores: four decimals. */
export function formatScore(score: number): string {
  return Number.isFinite(score) ? score.toFixed(4) : String(score);
}

export const MAX_K = 100;
export const DEFAULT_K = 10;

/** `k` from the form: a whole number in 1..100, else null. */
export function parseK(text: string): number | null {
  const k = Number(text);
  return Number.isInteger(k) && k >= 1 && k <= MAX_K ? k : null;
}

/** A pasted vector (a JSON array of numbers) of the collection's dimension, or why not. */
export function parseVector(text: string, dimension: number | null): { vector: number[] } | { error: string } {
  const trimmed = text.trim();
  if (!trimmed) return { error: 'Paste a vector: a JSON array of numbers.' };
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return { error: 'Not JSON: paste an array such as [0.1, 0.2, …].' };
  }
  if (!Array.isArray(parsed) || parsed.length === 0 || !parsed.every((n) => typeof n === 'number' && Number.isFinite(n)))
    return { error: 'The vector must be a non-empty array of numbers.' };
  if (dimension !== null && parsed.length !== dimension)
    return { error: `The vector has ${plural(parsed.length, 'number')}; this collection takes ${dimension}.` };
  return { vector: parsed as number[] };
}

/** What the search form holds: its mode, the input of each mode, and `k`. */
export interface SearchDraft {
  mode: VectorSearchMode;
  vector: string;
  id: string;
  text: string;
  k: string;
}

/** The query the form sends, or what stops it (`textSearch`: the collection records a model). */
export function searchQuery(
  draft: SearchDraft,
  { dimension, textSearch }: { dimension: number | null; textSearch: boolean },
): { query: VectorSearchQuery } | { error: string } {
  const k = parseK(draft.k);
  if (k === null) return { error: `Top k is a whole number from 1 to ${MAX_K}.` };
  if (draft.mode === 'vector') {
    const parsed = parseVector(draft.vector, dimension);
    return 'error' in parsed ? parsed : { query: { mode: 'vector', vector: parsed.vector, k } };
  }
  if (draft.mode === 'id') {
    const id = draft.id.trim();
    return id ? { query: { mode: 'id', id, k } } : { error: 'Give the id of a stored vector.' };
  }
  if (!textSearch) return { error: TEXT_SEARCH_UNAVAILABLE };
  const text = draft.text.trim();
  return text ? { query: { mode: 'text', text, k } } : { error: 'Type the text to search for.' };
}

export const TEXT_SEARCH_UNAVAILABLE =
  'This collection records no embedding model: search it by vector or by the id of a stored vector.';

/** The rule `/api/vectors` checks a collection's name with (the vector store's). */
export const COLLECTION_NAME = /^[A-Za-z0-9_][A-Za-z0-9_.~-]{0,254}$/;
export const MAX_DIMENSION = 65_536;

export interface NewCollectionProblems {
  name?: string;
  dimension?: string;
}

/** What stops a new collection, by field: nothing when it can be sent. */
export function newCollectionProblems(
  { name, dimension }: { name: string; dimension: string },
  taken: readonly string[] = [],
): NewCollectionProblems {
  const problems: NewCollectionProblems = {};
  const trimmed = name.trim();
  if (!trimmed) problems.name = 'Give the collection a name.';
  else if (!COLLECTION_NAME.test(trimmed))
    problems.name = 'Letters, digits, _ . ~ and -, starting with a letter, a digit or _.';
  else if (taken.includes(trimmed)) problems.name = `A collection named ${trimmed} already exists.`;
  const size = Number(dimension);
  if (!dimension.trim()) problems.dimension = 'Give the dimension of its vectors.';
  else if (!Number.isInteger(size) || size < 1 || size > MAX_DIMENSION)
    problems.dimension = `A whole number from 1 to ${COUNT.format(MAX_DIMENSION)}.`;
  return problems;
}

/** Which field an error of the create call belongs under: a taken or invalid name, else none. */
export function createErrorField(status: number, message: string): 'name' | 'dimension' | null {
  if (status === 409) return 'name';
  if (status === 400 || status === 422) return /dimension/i.test(message) ? 'dimension' : 'name';
  return null;
}
