/**
 * One vectors API, two implementations (the Datasets pattern, `createWorkspaceDatasetsApi`): a
 * workspace's over `/api/vectors` (the collections it shows: its own, and the others its offer
 * leaves open) and Platform's (every collection, Platform Settings › Data › Vector store, #1723).
 *
 * Every call resolves with the data or rejects with a `VectorsApiError` (its status and the
 * API's reason). Creating a collection and deleting vectors are a workspace's owners' and
 * admins'; dropping a collection is the platform admin's (the API decides, 403 otherwise).
 */
import { authFetch } from '@/stores/auth';
import type { Fetch } from '@/app/settings/system/data/data-api';
import type {
  NewVectorCollection,
  VectorCollection,
  VectorPage,
  VectorSearchQuery,
  VectorSearchResult,
  VectorsScope,
} from './vectors-types';

export interface VectorPageOptions {
  /** 1..500, 50 by default. */
  limit?: number;
  /** The previous page's `next_cursor`; none for the first page. */
  cursor?: string | null;
  includeVectors?: boolean;
}

export interface VectorsApi {
  readonly scope: VectorsScope;
  /** Every collection the scope shows: name, dimension, distance, vectors, placement. */
  list(signal?: AbortSignal): Promise<VectorCollection[]>;
  /** One collection, with the embedding model its vectors record (`text_search`). */
  describe(name: string, signal?: AbortSignal): Promise<VectorCollection>;
  /** One page of its vectors, with their payload and metadata. */
  vectors(name: string, options?: VectorPageOptions, signal?: AbortSignal): Promise<VectorPage>;
  /** The `k` nearest vectors to a vector, a stored vector (by id) or a text. */
  search(name: string, query: VectorSearchQuery, signal?: AbortSignal): Promise<VectorSearchResult>;
  /** A new, empty collection (409: the name is taken, 400: it is invalid). */
  create(collection: NewVectorCollection): Promise<VectorCollection>;
  /** Deletes vectors by id (at most 1000); answers the collection after. */
  deleteVectors(name: string, ids: string[]): Promise<VectorCollection>;
  /** Drops the collection and every vector in it. */
  drop(name: string): Promise<void>;
}

export class VectorsApiError extends Error {
  constructor(
    message: string,
    readonly status: number = 0,
  ) {
    super(message);
    this.name = 'VectorsApiError';
  }
}

/** The API's reason (`detail`, or a validation error's first message), else the status text. */
export async function readVectorsError(response: Response): Promise<string> {
  try {
    const body = await response.json();
    if (typeof body?.detail === 'string') return body.detail;
    if (Array.isArray(body?.detail) && typeof body.detail[0]?.msg === 'string') return body.detail[0].msg;
  } catch {
    // Not JSON: the status text says it.
  }
  return response.statusText || `Request failed (HTTP ${response.status})`;
}

const seg = (value: string) => encodeURIComponent(value);

/** The search body: the query's one field and `k`. */
function searchBody(query: VectorSearchQuery): Record<string, unknown> {
  if (query.mode === 'vector') return { vector: query.vector, k: query.k };
  if (query.mode === 'id') return { id: query.id, k: query.k };
  return { text: query.text, k: query.k };
}

/**
 * The calls of one scope: `base` is where the collections are (`list`, `create`), `base/{name}`
 * one of them; `params` go on every call.
 */
function createVectorsApi(
  scope: VectorsScope,
  base: string,
  listPath: string,
  params: Record<string, string>,
  fetcher: Fetch,
): VectorsApi {
  const url = (path: string, extra: Record<string, string> = {}) => {
    const query = new URLSearchParams({ ...params, ...extra }).toString();
    return `${base}${path}${query ? `?${query}` : ''}`;
  };
  const call = async (path: string, init: RequestInit = {}, extra: Record<string, string> = {}): Promise<Response> => {
    const response = await fetcher(url(path, extra), init);
    if (!response.ok) throw new VectorsApiError(await readVectorsError(response), response.status);
    return response;
  };
  const json = (body: unknown): RequestInit => ({
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return {
    scope,
    list: async (signal) =>
      ((await (await call(listPath, { signal })).json()) as { collections?: VectorCollection[] }).collections ?? [],
    describe: async (name, signal) => (await (await call(`/${seg(name)}`, { signal })).json()) as VectorCollection,
    vectors: async (name, options = {}, signal) => {
      const extra: Record<string, string> = { limit: String(options.limit ?? 50) };
      if (options.cursor) extra.cursor = options.cursor;
      if (options.includeVectors) extra.include_vectors = 'true';
      return (await (await call(`/${seg(name)}/vectors`, { signal }, extra)).json()) as VectorPage;
    },
    search: async (name, query, signal) =>
      (await (
        await call(`/${seg(name)}/search`, { method: 'POST', signal, ...json(searchBody(query)) })
      ).json()) as VectorSearchResult,
    create: async (collection) =>
      (await (await call(listPath, { method: 'POST', ...json(collection) })).json()) as VectorCollection,
    deleteVectors: async (name, ids) =>
      (await (await call(`/${seg(name)}/vectors`, { method: 'DELETE', ...json({ ids }) })).json()) as VectorCollection,
    drop: async (name) => {
      await call(`/${seg(name)}`, { method: 'DELETE' });
    },
  };
}

/** The collections of a workspace, over `/api/vectors` (every call names the workspace). */
export function createWorkspaceVectorsApi(workspaceId: string, fetcher: Fetch = authFetch): VectorsApi {
  return createVectorsApi('workspace', '/api/vectors', '/', { workspace_id: workspaceId }, fetcher);
}

/** The platform's routes: every collection, the platform admin's alone. */
export const PLATFORM_VECTORS_BASE = '/api/vectors/admin/collections';

/**
 * Every collection of the vector store, over the platform admin's `/api/vectors/admin/collections`
 * (Platform Settings › Data › Vector store): the same operations as a workspace's, through the same
 * service, with no workspace's offer in between. Each collection names the workspace it is placed
 * in (`workspace_name`); one created here is placed in none (the platform's).
 */
export function createPlatformVectorsApi(fetcher: Fetch = authFetch): VectorsApi {
  return createVectorsApi('platform', PLATFORM_VECTORS_BASE, '', {}, fetcher);
}
