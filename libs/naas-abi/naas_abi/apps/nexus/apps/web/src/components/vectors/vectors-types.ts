/** The vector shapes shared by the workspace feature and Platform Settings › Data › Vector store. */

/** Where the collections come from: Platform Settings (every one) or a workspace (what it shows). */
export type VectorsScope = 'platform' | 'workspace';

/** The distances a new collection may take (`/api/vectors` `CreateVectorCollectionRequest`). */
export const DISTANCES = ['cosine', 'euclidean', 'l2', 'dot', 'l1'] as const;
export type Distance = (typeof DISTANCES)[number];

export interface VectorCollection {
  name: string;
  /** Null when the backend cannot say (named vectors, for instance). */
  dimension: number | null;
  distance: string | null;
  vectors: number;
  /** The workspace it is placed in; null for the platform's (or an organization's). */
  workspace_id: string | null;
  /** Platform Settings only: that workspace's name (null: the platform's, or a name unknown). */
  workspace_name?: string | null;
  /** The model a semantic search embeds the query with (a model registry id); null: none. */
  embedding_model?: string | null;
  /** Where that model comes from: the setting Nexus stores, the first vector's metadata, none. */
  model_source?: ModelSource;
  /** Whether a semantic search is possible (the collection has a model). */
  text_search?: boolean;
  /** Whether the store searches it by keyword. */
  keyword_search?: boolean;
}

export type ModelSource = 'setting' | 'vectors' | 'none';

/** An embedding model of the model registry; `dimension` is null when it does not say it. */
export interface EmbeddingModelOption {
  id: string;
  name: string;
  provider: string;
  dimension: number | null;
  default: boolean;
}

/** A stored vector: its id, payload and metadata (the vector itself only when asked). */
export interface VectorDocument {
  id: string;
  metadata: Record<string, unknown>;
  payload: Record<string, unknown> | null;
  vector: number[] | null;
}

export interface VectorPage {
  vectors: VectorDocument[];
  /** Pass back as `cursor` for the next page; null on the last one. */
  next_cursor: string | null;
  limit: number;
}

export type VectorSearchMode = 'vector' | 'id' | 'text' | 'keyword';

/**
 * Exactly one of a vector, a stored vector's id ("more like this"), a text embedded with the
 * collection's model (semantic, at least `minScore`) or keywords (every word in the text
 * `fields`, narrowed by exact `filters`, field → value).
 */
export type VectorSearchQuery =
  | { mode: 'vector'; vector: number[]; k: number }
  | { mode: 'id'; id: string; k: number }
  | { mode: 'text'; text: string; k: number; minScore?: number | null }
  | { mode: 'keyword'; keyword: string; k: number; fields?: string[]; filters?: Record<string, string> };

/** A search hit: its score is 1 for an unranked keyword hit. */
export interface VectorHit {
  id: string;
  score: number;
  metadata: Record<string, unknown> | null;
  payload: Record<string, unknown> | null;
  vector: number[] | null;
}

export interface VectorSearchResult {
  mode: VectorSearchMode;
  hits: VectorHit[];
}

/** A new collection: its dimension, or the embedding model it records (which says it). */
export interface NewVectorCollection {
  name: string;
  dimension?: number | null;
  distance: Distance;
  embedding_model?: string | null;
}
