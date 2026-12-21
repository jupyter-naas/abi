'use client';

/**
 * A workspace's vector collections, read once for the sidebar's Vectors column and the page
 * (`/workspace/{id}/vectors`): one request serves both. The sidebar's search lives here too, and
 * its model and dimension filters, which narrow the sidebar and the page alike.
 */
import { create } from 'zustand';
import { createWorkspaceVectorsApi, type VectorsApi } from '@/components/vectors/vectors-api';
import { ALL_MODELS_AND_DIMENSIONS, type ModelDimensionChoice } from '@/components/vectors/vectors-model';
import type { VectorCollection } from '@/components/vectors/vectors-types';
import {
  FEATURE_LIST_TTL_MS,
  cachedFetch,
  defineWorkspaceList,
  peekList,
  prefetchList,
  readList,
} from '@/lib/feature-list-cache';
import { onResourceSessionChange, pathUnder } from '@/lib/resource-cache';
import { msg, type Text } from '@/i18n/message';
import { authFetch } from './auth';

export type { VectorCollection } from '@/components/vectors/vectors-types';

/**
 * A workspace's collections (`GET /api/vectors/?workspace_id=`). Dropped by any change under
 * `/api/vectors` (create, drop, delete vectors, change the model, the platform's too); a
 * search only reads.
 */
export const VECTOR_COLLECTIONS = defineWorkspaceList(
  'vector-collections',
  FEATURE_LIST_TTL_MS.vectors,
  (path) => pathUnder(path, '/api/vectors') && !path.endsWith('/search'),
);

const parseCollections = (body: unknown): VectorCollection[] =>
  (body as { collections?: VectorCollection[] } | null)?.collections ?? [];

const listUrl = (workspaceId: string) => `/api/vectors/?${new URLSearchParams({ workspace_id: workspaceId })}`;

/** `GET /api/vectors/?workspace_id=` through the cache (search reads the same answer as the page). */
export function readVectorCollections(workspaceId: string): Promise<Response> {
  return readList(VECTOR_COLLECTIONS, { workspaceId }, () => authFetch(listUrl(workspaceId)));
}

/** Warm a workspace's collections (rail hover). */
export function prefetchVectorCollections(workspaceId: string): void {
  prefetchList(VECTOR_COLLECTIONS, { workspaceId }, () => authFetch(listUrl(workspaceId)));
}

interface VectorsState {
  collections: VectorCollection[];
  /** True only while there is no list to show for the workspace (never during a background refresh). */
  loading: boolean;
  /** A list of the workspace is shown (empty or not). */
  loaded: boolean;
  /** The API's reason as received, else a message (the sidebar's words: the shell shows it everywhere). */
  error: Text | null;
  /** The workspace the collections (and the search) belong to. */
  workspaceId: string | null;
  /** The sidebar's search (a collection's name or distance). */
  searchQuery: string;
  /** The sidebar's "All models" / "All dimensions" choice ('' for all). */
  modelDimension: ModelDimensionChoice;
  /** Shows the collections held at once; reads them again when old, or on `force`. */
  fetchCollections: (workspaceId: string | null | undefined, options?: { force?: boolean }) => Promise<void>;
  setSearchQuery: (query: string) => void;
  setModelDimension: (choice: Partial<ModelDimensionChoice>) => void;
}

/** The vectors API of a workspace. */
export function vectorsApiFor(workspaceId: string): VectorsApi {
  return createWorkspaceVectorsApi(workspaceId);
}

export const useVectorsStore = create<VectorsState>()((set, get) => ({
  collections: [],
  loading: false,
  loaded: false,
  error: null,
  workspaceId: null,
  searchQuery: '',
  modelDimension: ALL_MODELS_AND_DIMENSIONS,

  fetchCollections: async (workspaceId, options) => {
    if (!workspaceId) return;
    const params = { workspaceId };
    // Another workspace: its own collections, no search nor filter carried over.
    if (get().workspaceId !== workspaceId)
      set({
        workspaceId,
        collections: [],
        loaded: false,
        searchQuery: '',
        modelDimension: ALL_MODELS_AND_DIMENSIONS,
      });
    // The collections held show at once; a background read never empties them.
    const held = peekList(VECTOR_COLLECTIONS, params, parseCollections);
    if (held) set({ collections: held.data, loaded: true, loading: false, error: null });
    else set({ loading: !get().loaded, error: null });
    if (held?.fresh && !options?.force) return;
    try {
      // Callers at the same time (the page and the sidebar) share one request.
      const collections = await createWorkspaceVectorsApi(
        workspaceId,
        cachedFetch(VECTOR_COLLECTIONS, params, authFetch, { force: options?.force }),
      ).list();
      if (get().workspaceId === workspaceId) set({ collections, loaded: true, loading: false });
    } catch (error) {
      if (get().workspaceId === workspaceId)
        set({
          loading: false,
          error: error instanceof Error && error.message ? error.message : msg('shell.sidebar.vectors.loadFailed'),
        });
    }
  },

  setSearchQuery: (query) => set({ searchQuery: query }),
  setModelDimension: (choice) => set((state) => ({ modelDimension: { ...state.modelDimension, ...choice } })),
}));

// Another identity: nothing of the previous one is shown.
onResourceSessionChange(() =>
  useVectorsStore.setState({
    collections: [],
    workspaceId: null,
    loading: false,
    loaded: false,
    error: null,
    searchQuery: '',
    modelDimension: ALL_MODELS_AND_DIMENSIONS,
  }),
);
