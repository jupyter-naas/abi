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

export type { VectorCollection } from '@/components/vectors/vectors-types';

interface VectorsState {
  collections: VectorCollection[];
  loading: boolean;
  error: string | null;
  /** The workspace the collections (and the search) belong to. */
  workspaceId: string | null;
  /** The sidebar's search (a collection's name or distance). */
  searchQuery: string;
  /** The sidebar's "All models" / "All dimensions" choice ('' for all). */
  modelDimension: ModelDimensionChoice;
  fetchCollections: (workspaceId: string | null | undefined) => Promise<void>;
  setSearchQuery: (query: string) => void;
  setModelDimension: (choice: Partial<ModelDimensionChoice>) => void;
}

/** The vectors API of a workspace. */
export function vectorsApiFor(workspaceId: string): VectorsApi {
  return createWorkspaceVectorsApi(workspaceId);
}

let inflight: { workspaceId: string; promise: Promise<void> } | null = null;

export const useVectorsStore = create<VectorsState>()((set, get) => ({
  collections: [],
  loading: false,
  error: null,
  workspaceId: null,
  searchQuery: '',
  modelDimension: ALL_MODELS_AND_DIMENSIONS,

  fetchCollections: (workspaceId) => {
    if (!workspaceId) return Promise.resolve();
    if (inflight?.workspaceId === workspaceId) return inflight.promise;
    const run = async () => {
      // Another workspace: its own collections, no search nor filter carried over.
      if (get().workspaceId !== workspaceId)
        set({ workspaceId, collections: [], searchQuery: '', modelDimension: ALL_MODELS_AND_DIMENSIONS });
      set({ loading: true, error: null });
      try {
        const collections = await vectorsApiFor(workspaceId).list();
        if (get().workspaceId === workspaceId) set({ collections, loading: false });
      } catch (error) {
        if (get().workspaceId === workspaceId)
          set({ loading: false, error: error instanceof Error ? error.message : 'Could not load the collections' });
      } finally {
        if (inflight?.workspaceId === workspaceId) inflight = null;
      }
    };
    const promise = run();
    inflight = { workspaceId, promise };
    return promise;
  },

  setSearchQuery: (query) => set({ searchQuery: query }),
  setModelDimension: (choice) => set((state) => ({ modelDimension: { ...state.modelDimension, ...choice } })),
}));
