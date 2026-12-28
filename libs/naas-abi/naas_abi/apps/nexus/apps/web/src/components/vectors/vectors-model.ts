/**
 * Vectors, pure: the figures, the placement, the embedding model, a point's metadata, a search
 * hit's title, the search form's checks and the new collection's. The views
 * are `vectors-dashboard.tsx` and `vector-collection-page.tsx`.
 */
import { msg, translate, type Message, type Text } from '@/i18n/message';
import { formatter, type Formatter } from '@/i18n/format';
import type {
  EmbeddingModelOption,
  VectorCollection,
  VectorDocument,
  VectorHit,
  VectorSearchQuery,
} from './vectors-types';

/** Shows a `Text` in the page's language: a component passes its `useText()`. */
export type TextOf = (value: Text) => string;

/** "1,200" (a count) in the page's language, "—" when unknown. A component passes its `useFormatter()`. */
export function formatCount(value: number | null | undefined, format: Formatter = formatter()): string {
  return typeof value === 'number' && Number.isFinite(value) ? format.number(value) : '—';
}

/**
 * Where a collection is placed, as a workspace sees it: its own ("This workspace"), the
 * platform's (or an organization's: placed in no workspace), or another workspace's (Platform
 * Settings lists those; a workspace never shows one).
 */
export function placementLabel(
  collection: Pick<VectorCollection, 'workspace_id'>,
  workspaceId: string | null,
  text: TextOf = translate,
): string {
  if (!collection.workspace_id) return text(msg('vectors.placement.platform'));
  if (workspaceId && collection.workspace_id === workspaceId) return text(msg('vectors.placement.thisWorkspace'));
  return text(msg('vectors.placement.workspace', { id: collection.workspace_id }));
}

/**
 * Where a collection is placed, as Platform Settings says it: the workspace's name (its id when
 * the name is unknown), or "Platform" for one placed in no workspace.
 */
export function platformPlacementLabel(
  collection: Pick<VectorCollection, 'workspace_id' | 'workspace_name'>,
  text: TextOf = translate,
): string {
  if (!collection.workspace_id) return text(msg('vectors.placement.platform'));
  return collection.workspace_name?.trim() || text(msg('vectors.placement.workspace', { id: collection.workspace_id }));
}

/** "384 dimensions · cosine" (a card's line); what is unknown is left out. */
export function collectionSubtitle(
  collection: Pick<VectorCollection, 'dimension' | 'distance'>,
  text: TextOf = translate,
): string {
  const parts: string[] = [];
  if (collection.dimension !== null && collection.dimension !== undefined)
    parts.push(text(msg('vectors.model.dimensions', { count: collection.dimension })));
  if (collection.distance) parts.push(collection.distance);
  return parts.join(' · ');
}

/** The collections whose name, distance or model holds every word of the search. */
export function filterCollections<T extends VectorCollection>(collections: T[], query: string): T[] {
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return collections;
  return collections.filter((c) => {
    const text = [c.name, c.distance ?? '', c.embedding_model ?? ''].join(' ').toLowerCase();
    return words.every((word) => text.includes(word));
  });
}

// -- the embedding model ------------------------------------------------------------------

/** What a collection without a model is listed under, last. */
export const NO_MODEL: Message = msg('vectors.model.noModel');

/** The collection's embedding model, '' when it has none. */
export function modelOf(collection: Pick<VectorCollection, 'embedding_model'>): string {
  return collection.embedding_model?.trim() ?? '';
}

/** What the model does for the collection, as the Info tab says it. */
export function modelStatusLabel(collection: Pick<VectorCollection, 'embedding_model'>): Message {
  return modelOf(collection) ? msg('vectors.model.statusOn') : msg('vectors.model.statusOff');
}

/**
 * Why the collection's model cannot change, null when it can. The vector store keeps a recorded
 * model while the collection holds vectors (they would no longer compare with new ones); an empty
 * collection's changes or clears, and a collection without one takes a first one.
 */
export function modelLock(collection: Pick<VectorCollection, 'embedding_model' | 'vectors'>): Message | null {
  const model = modelOf(collection);
  if (!model || !(collection.vectors > 0)) return null;
  return msg('vectors.model.locked', { count: collection.vectors, model });
}

export interface ModelGroup<T> {
  /** The model, null for the collections without one. */
  model: string | null;
  label: string;
  collections: T[];
}

/**
 * The collections by embedding model: the models A to Z, then "No model" (`noModel`, in the
 * caller's words); each A to Z.
 */
export function groupByModel<T extends VectorCollection>(
  collections: T[],
  noModel: string = translate(NO_MODEL),
): ModelGroup<T>[] {
  const byModel = new Map<string, T[]>();
  for (const collection of collections) {
    const model = modelOf(collection);
    byModel.set(model, [...(byModel.get(model) ?? []), collection]);
  }
  const byName = (a: T, b: T) => a.name.localeCompare(b.name);
  const models = [...byModel.keys()].filter(Boolean).sort((a, b) => a.localeCompare(b));
  const groups: ModelGroup<T>[] = models.map((model) => ({
    model,
    label: model,
    collections: [...(byModel.get(model) ?? [])].sort(byName),
  }));
  const none = byModel.get('');
  if (none) groups.push({ model: null, label: noModel, collections: [...none].sort(byName) });
  return groups;
}

// -- the model and dimension filters ---------------------------------------------------------

/** The model filter's choice for the collections without a model. */
export const NO_MODEL_CHOICE = '__none__';

/**
 * A model and a dimension to narrow the collections to ('' for all). `model` is a model id or
 * `NO_MODEL_CHOICE`; `dimension` is a dimension as digits ("1024").
 */
export interface ModelDimensionChoice {
  model: string;
  dimension: string;
}

export const ALL_MODELS_AND_DIMENSIONS: ModelDimensionChoice = { model: '', dimension: '' };

/** The filters' options: the models A to Z (and whether some have none), the dimensions in order. */
export function modelDimensionOptions(collections: Pick<VectorCollection, 'embedding_model' | 'dimension'>[]): {
  models: string[];
  noModel: boolean;
  dimensions: number[];
} {
  const models = [...new Set(collections.map(modelOf).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  const dimensions = [
    ...new Set(collections.map((c) => c.dimension).filter((d): d is number => d !== null && d !== undefined)),
  ].sort((a, b) => a - b);
  return { models, noModel: collections.some((c) => !modelOf(c)), dimensions };
}

/** Whether the collection has the chosen model and dimension. */
export function matchesModelDimension(
  collection: Pick<VectorCollection, 'embedding_model' | 'dimension'>,
  choice: ModelDimensionChoice,
): boolean {
  const model = modelOf(collection);
  if (choice.model === NO_MODEL_CHOICE ? model !== '' : choice.model !== '' && model !== choice.model) return false;
  return choice.dimension === '' || String(collection.dimension ?? '') === choice.dimension;
}

/** "Qwen3 Embedding · ollama · 1,024 dims": a model in a picker. A component passes its `useText()`. */
export function modelOptionLabel(model: EmbeddingModelOption, text: TextOf = translate): string {
  const parts = [model.name || model.id];
  if (model.provider) parts.push(model.provider);
  parts.push(
    text(
      model.dimension === null
        ? msg('vectors.model.anyDimension')
        : msg('vectors.model.dims', { count: model.dimension }),
    ),
  );
  const label = parts.join(' · ');
  return model.default ? text(msg('vectors.model.defaultOption', { label })) : label;
}

/** The models a collection of `dimension` may take: its dimension's, and those that say none. */
export function modelsForDimension(models: EmbeddingModelOption[], dimension: number | null): EmbeddingModelOption[] {
  return models.filter((model) => model.dimension === null || dimension === null || model.dimension === dimension);
}

// -- a search hit -------------------------------------------------------------------------

/** The fields a hit's title is read from, in order; else its id. */
export const TITLE_FIELDS = ['full_name', 'name', 'title', 'label'] as const;
/** The field holding the point's long text (a CV, a chunk): shown on demand only. */
export const TEXT_FIELD = 'text';

/**
 * A point's key/values are its metadata (the industry's word; Qdrant calls them its payload): the
 * views name them from the catalog (`vectors.metadata`).
 */
/** Next to that label in Platform Settings when the vector store is Qdrant (Qdrant's own word). */
export const QDRANT_METADATA_HINT = 'Qdrant: payload';

type PointParts = Pick<VectorHit, 'metadata'>;

/**
 * A point's metadata, `{}` when it has none. The API sends one metadata: a point written with
 * an older nested payload has that payload's keys in it already.
 */
export function pointMetadata(point: PointParts): Record<string, unknown> {
  return point.metadata ?? {};
}

/** A hit's readable title: the first of `full_name`, `name`, `title`, `label` it holds, else its id. */
export function hitTitle(hit: Pick<VectorHit, 'id' | 'metadata'>): string {
  const metadata = pointMetadata(hit);
  for (const key of TITLE_FIELDS) {
    const value = metadata[key];
    if (typeof value === 'string' && value.trim()) return value.trim();
    if (typeof value === 'number') return String(value);
  }
  return hit.id;
}

/** A hit's long text (its metadata's `text`), '' when it has none. */
export function hitText(hit: PointParts): string {
  const value = pointMetadata(hit)[TEXT_FIELD];
  return typeof value === 'string' ? value : cellText(value);
}

/** Left out of the pretty-print: the `embedding_*` keys and the long `text`. */
const hidden = (key: string) => key === TEXT_FIELD || key.startsWith('embedding_');

/** What the Metadata cell shows: the point's metadata without `embedding_*` and `text`. */
export function shownMetadata(hit: PointParts): Record<string, unknown> {
  return Object.fromEntries(Object.entries(pointMetadata(hit)).filter(([key]) => !hidden(key)));
}

/** The Metadata cell: indented JSON, '' when nothing is left to show. */
export function shownMetadataJson(hit: PointParts): string {
  const shown = shownMetadata(hit);
  return Object.keys(shown).length === 0 ? '' : JSON.stringify(shown, null, 2);
}

/** The metadata keys of the points, A to Z. */
export function metadataKeys(documents: PointParts[]): string[] {
  const keys = new Set<string>();
  for (const document of documents) for (const key of Object.keys(pointMetadata(document))) keys.add(key);
  return [...keys].sort((a, b) => a.localeCompare(b));
}

/** A value as one line of text: what a cell shows, sorts, filters and exports; null is ''. */
export function cellText(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return JSON.stringify(value);
}

/** Search results' scores: three decimals. */
export function formatScore(score: number): string {
  return Number.isFinite(score) ? score.toFixed(3) : String(score);
}

export const MAX_K = 100;
export const DEFAULT_K = 10;

/** `k` from the form: a whole number in 1..100, else null. */
export function parseK(text: string): number | null {
  const k = Number(text);
  return Number.isInteger(k) && k >= 1 && k <= MAX_K ? k : null;
}

/** The Search tab's modes: both take a text. */
export type TextSearchMode = 'semantic' | 'keyword';

/**
 * What the search form holds: its mode, the text, `k`, the minimum score (semantic), and the
 * keyword options: the metadata keys searched (comma separated; `text` when empty) and exact
 * filters (`metadata key = value`, one a line).
 */
export interface SearchDraft {
  mode: TextSearchMode;
  text: string;
  k: string;
  minScore: string;
  fields: string;
  filters: string;
}

export const EMPTY_SEARCH: SearchDraft = { mode: 'semantic', text: '', k: String(DEFAULT_K), minScore: '', fields: '', filters: '' };

/** `metadata key = value` lines as exact filters, or the first line that is not one. */
export function parseFilters(text: string): { filters: Record<string, string> } | { error: Message } {
  const filters: Record<string, string> = {};
  for (const line of text.split('\n')) {
    if (!line.trim()) continue;
    const at = line.indexOf('=');
    const field = at < 0 ? '' : line.slice(0, at).trim();
    const value = at < 0 ? '' : line.slice(at + 1).trim();
    if (!field || !value) return { error: msg('vectors.search.errors.filterLine', { line: line.trim() }) };
    filters[field] = value;
  }
  return { filters };
}

/** The query the form sends, or what stops it (`textSearch`: the collection has a model). */
export function searchQuery(
  draft: SearchDraft,
  { textSearch, keywordSearch }: { textSearch: boolean; keywordSearch: boolean },
): { query: VectorSearchQuery } | { error: Message } {
  const k = parseK(draft.k);
  if (k === null) return { error: msg('vectors.search.errors.topK', { max: MAX_K }) };
  const text = draft.text.trim();
  if (draft.mode === 'keyword') {
    if (!keywordSearch) return { error: KEYWORD_SEARCH_UNAVAILABLE };
    if (!text) return { error: msg('vectors.search.errors.keywordEmpty') };
    const parsed = parseFilters(draft.filters);
    if ('error' in parsed) return parsed;
    const fields = draft.fields
      .split(',')
      .map((field) => field.trim())
      .filter(Boolean);
    return { query: { mode: 'keyword', keyword: text, k, fields, filters: parsed.filters } };
  }
  if (!textSearch) return { error: TEXT_SEARCH_UNAVAILABLE };
  if (!text) return { error: msg('vectors.search.errors.textEmpty') };
  let minScore: number | null = null;
  if (draft.minScore.trim()) {
    minScore = Number(draft.minScore);
    if (!Number.isFinite(minScore)) return { error: msg('vectors.search.errors.minScore') };
  }
  return { query: { mode: 'text', text, k, minScore } };
}

export const TEXT_SEARCH_UNAVAILABLE: Message = msg('vectors.search.errors.textUnavailable');
export const KEYWORD_SEARCH_UNAVAILABLE: Message = msg('vectors.search.errors.keywordUnavailable');

/** The rule `/api/vectors` checks a collection's name with (the vector store's). */
export const COLLECTION_NAME = /^[A-Za-z0-9_][A-Za-z0-9_.~-]{0,254}$/;
export const MAX_DIMENSION = 65_536;

/** A field's problem: the form's (a message) or the API's refusal (its words, as received). */
export interface NewCollectionProblems {
  name?: Text;
  dimension?: Text;
}

/**
 * What stops a new collection, by field: nothing when it can be sent. `modelDimension`: the
 * chosen model says the dimension, so none is asked for.
 */
export function newCollectionProblems(
  { name, dimension, modelDimension = null }: { name: string; dimension: string; modelDimension?: number | null },
  taken: readonly string[] = [],
): NewCollectionProblems {
  const problems: NewCollectionProblems = {};
  const trimmed = name.trim();
  if (!trimmed) problems.name = msg('vectors.newCollection.errors.nameRequired');
  else if (!COLLECTION_NAME.test(trimmed)) problems.name = msg('vectors.newCollection.errors.nameInvalid');
  else if (taken.includes(trimmed)) problems.name = msg('vectors.newCollection.errors.nameTaken', { name: trimmed });
  const size = Number(dimension);
  if (modelDimension !== null) return problems;
  if (!dimension.trim()) problems.dimension = msg('vectors.newCollection.errors.dimensionRequired');
  else if (!Number.isInteger(size) || size < 1 || size > MAX_DIMENSION)
    problems.dimension = msg('vectors.newCollection.errors.dimensionRange', { max: MAX_DIMENSION });
  return problems;
}

/** Which field an error of the create call belongs under: a taken or invalid name, else none. */
export function createErrorField(status: number, message: string): 'name' | 'dimension' | null {
  if (status === 409) return 'name';
  if (status === 400 || status === 422) return /dimension/i.test(message) ? 'dimension' : 'name';
  return null;
}

// -- the query's words, marked in a hit's text --------------------------------------------------

/** Words a query holds that say nothing on their own: never marked. */
const STOP_WORDS = new Set(
  (
    'a an and are as at be by for from in into is it of on or the to with ' +
    'au aux avec ce ces dans de des du en et la le les leur leurs ou par pour qui que sa se ses son sur un une'
  ).split(' '),
);

/** The query's words worth marking: two characters or more, or a number; no stop word; once each. */
export function queryTerms(query: string): string[] {
  const words = query.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
  const kept = words.filter((word) => (word.length >= 2 || /^\p{N}+$/u.test(word)) && !STOP_WORDS.has(word));
  return [...new Set(kept)];
}

export interface MarkedPart {
  text: string;
  /** One of the query's words, in any case. */
  match: boolean;
}

/** `text` cut where the query's words are, whole words only, in any case. */
export function markedParts(text: string, terms: string[]): MarkedPart[] {
  if (!text || terms.length === 0) return text ? [{ text, match: false }] : [];
  const escaped = [...terms].sort((a, b) => b.length - a.length).map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  const pattern = new RegExp(`(?<![\\p{L}\\p{N}])(${escaped.join('|')})(?![\\p{L}\\p{N}])`, 'giu');
  const parts: MarkedPart[] = [];
  let last = 0;
  for (const found of text.matchAll(pattern)) {
    const start = found.index ?? 0;
    if (start > last) parts.push({ text: text.slice(last, start), match: false });
    parts.push({ text: found[0], match: true });
    last = start + found[0].length;
  }
  if (last < text.length) parts.push({ text: text.slice(last), match: false });
  return parts;
}
