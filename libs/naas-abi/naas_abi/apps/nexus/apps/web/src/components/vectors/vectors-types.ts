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
  /** Only from `describe`: the model its vectors record, which a text search embeds with. */
  embedding_model?: string | null;
  /** Only from `describe`: whether a text search is possible. */
  text_search?: boolean;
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

export type VectorSearchMode = 'vector' | 'id' | 'text';

/** Exactly one of a vector, a stored vector's id ("more like this") or a text. */
export type VectorSearchQuery =
  | { mode: 'vector'; vector: number[]; k: number }
  | { mode: 'id'; id: string; k: number }
  | { mode: 'text'; text: string; k: number };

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

export interface NewVectorCollection {
  name: string;
  dimension: number;
  distance: Distance;
}
