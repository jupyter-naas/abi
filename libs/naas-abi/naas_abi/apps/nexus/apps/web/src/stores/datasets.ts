'use client';

import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { createWorkspaceDatasetsApi, type DatasetsApi } from '@/components/datasets/datasets-api';
import type { DatasetInfo, DatasetQueryResult } from '@/components/datasets/datasets-types';
import { useWorkspaceStore } from './workspace';

export type {
  DatasetColumn,
  DatasetInfo,
  DatasetPartition,
  DatasetQueryResult,
  DatasetSnapshot,
} from '@/components/datasets/datasets-types';

interface DatasetsState {
  datasets: DatasetInfo[];
  loading: boolean;
  error: string | null;
  /** The workspace the datasets (and the filters) belong to. */
  workspaceId: string | null;
  /** The namespaces folded in the sidebar: every other one is open (new ones too). */
  collapsedNamespaces: string[];
  /** The sidebar's namespace picker: none picked, every namespace. Not persisted. */
  namespaceFilter: string[];
  /** The sidebar's search (a table's name, its namespace or a column). Not persisted. */
  searchQuery: string;
  fetchDatasets: (workspaceId?: string | null) => Promise<void>;
  toggleNamespace: (namespace: string) => void;
  toggleNamespaceFilter: (namespace: string) => void;
  setNamespaceFilter: (namespaces: string[]) => void;
  setSearchQuery: (query: string) => void;
  /** Clears the picker and the search. */
  clearFilters: () => void;
  describe: (namespace: string, name: string, workspaceId?: string | null) => Promise<DatasetInfo>;
  preview: (
    namespace: string,
    name: string,
    workspaceId?: string | null,
    limit?: number,
  ) => Promise<DatasetQueryResult>;
  query: (
    namespace: string,
    sql: string,
    workspaceId?: string | null,
    limit?: number,
  ) => Promise<DatasetQueryResult>;
}

function requireWorkspaceId(workspaceId?: string | null): string {
  const id = workspaceId ?? useWorkspaceStore.getState().currentWorkspaceId;
  if (!id) {
    throw new Error('workspace_id is required');
  }
  return id;
}

/** The datasets API of a workspace (the current one when none is given). */
export function datasetsApiFor(workspaceId?: string | null): DatasetsApi {
  return createWorkspaceDatasetsApi(requireWorkspaceId(workspaceId));
}

export const useDatasetsStore = create<DatasetsState>()(
  persist(
    (set, get) => ({
      datasets: [],
      loading: false,
      error: null,
      workspaceId: null,
      collapsedNamespaces: [],
      namespaceFilter: [],
      searchQuery: '',

      fetchDatasets: async (workspaceId) => {
        const id = requireWorkspaceId(workspaceId);
        // Another workspace: its own tables and no filter carried over.
        if (get().workspaceId !== id) {
          set({ workspaceId: id, datasets: [], namespaceFilter: [], searchQuery: '' });
        }
        set({ loading: true, error: null });
        try {
          const datasets = await createWorkspaceDatasetsApi(id).list();
          if (get().workspaceId === id) set({ datasets, loading: false });
        } catch (error) {
          if (get().workspaceId === id)
            set({
              loading: false,
              error: error instanceof Error ? error.message : 'Failed to load datasets',
            });
        }
      },

      toggleNamespace: (namespace) =>
        set({
          collapsedNamespaces: get().collapsedNamespaces.includes(namespace)
            ? get().collapsedNamespaces.filter((item) => item !== namespace)
            : [...get().collapsedNamespaces, namespace],
        }),

      toggleNamespaceFilter: (namespace) =>
        set({
          namespaceFilter: get().namespaceFilter.includes(namespace)
            ? get().namespaceFilter.filter((item) => item !== namespace)
            : [...get().namespaceFilter, namespace],
        }),

      setNamespaceFilter: (namespaces) => set({ namespaceFilter: namespaces }),

      setSearchQuery: (query) => set({ searchQuery: query }),

      clearFilters: () => set({ namespaceFilter: [], searchQuery: '' }),

      describe: (namespace, name, workspaceId) => datasetsApiFor(workspaceId).describe(namespace, name),

      preview: (namespace, name, workspaceId, limit = 100) =>
        datasetsApiFor(workspaceId).preview(namespace, name, { limit }),

      query: (namespace, sql, workspaceId, limit) => datasetsApiFor(workspaceId).query(namespace, sql, { limit }),
    }),
    { name: 'nexus-datasets', partialize: (state) => ({ collapsedNamespaces: state.collapsedNamespaces }) },
  ),
);
