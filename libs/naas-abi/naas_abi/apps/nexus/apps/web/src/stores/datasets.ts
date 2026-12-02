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
  /** Row counts still loading (`fetchDatasets` fills them in per namespace after the list). */
  countingRows: boolean;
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

/** The list request in flight: the page and the sidebar both fetch on mount, one request serves
 *  them. */
let inflight: { workspaceId: string; promise: Promise<void> } | null = null;
/** Bumped by each list: a row count of an older list (or workspace) is dropped. */
let generation = 0;
/** Namespaces counted at once: each count reads its tables, the dataset service serves them. */
const ROW_COUNT_CONCURRENCY = 2;

/** `rows` from `counts` on the tables of `namespace` (the others as they are). */
export function withRowCounts(
  datasets: DatasetInfo[],
  namespace: string,
  counts: Record<string, number>,
): DatasetInfo[] {
  return datasets.map((table) =>
    table.namespace === namespace && counts[table.name] !== undefined ? { ...table, rows: counts[table.name] } : table,
  );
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
      countingRows: false,
      error: null,
      workspaceId: null,
      collapsedNamespaces: [],
      namespaceFilter: [],
      searchQuery: '',

      fetchDatasets: (workspaceId) => {
        const id = requireWorkspaceId(workspaceId);
        if (inflight?.workspaceId === id) return inflight.promise;
        const run = async () => {
          const mine = ++generation;
          // Another workspace: its own tables and no filter carried over.
          if (get().workspaceId !== id) {
            set({ workspaceId: id, datasets: [], namespaceFilter: [], searchQuery: '' });
          }
          set({ loading: true, error: null });
          const api = createWorkspaceDatasetsApi(id);
          let datasets: DatasetInfo[];
          try {
            datasets = await api.list();
          } catch (error) {
            inflight = null;
            if (get().workspaceId === id)
              set({
                loading: false,
                countingRows: false,
                error: error instanceof Error ? error.message : 'Failed to load datasets',
              });
            return;
          }
          // The list is in: a refresh from now on lists again (and drops these counts).
          if (inflight?.workspaceId === id) inflight = null;
          if (get().workspaceId !== id || mine !== generation) return;
          // The rows counted for the previous list stay shown until their namespace is counted again.
          const previous = new Map(get().datasets.map((t) => [`${t.namespace}.${t.name}`, t.rows]));
          const kept = datasets.map((t) => ({ ...t, rows: t.rows ?? previous.get(`${t.namespace}.${t.name}`) ?? null }));
          set({ datasets: kept, loading: false, countingRows: kept.length > 0 });
          // Then the rows, namespace by namespace, without holding the list.
          const pending = [...new Set(datasets.map((t) => t.namespace))];
          const worker = async () => {
            for (let ns = pending.shift(); ns !== undefined; ns = pending.shift()) {
              try {
                const counts = await api.rows!(ns);
                if (get().workspaceId !== id || mine !== generation) return;
                set({ datasets: withRowCounts(get().datasets, ns, counts) });
              } catch {
                // Uncounted: the namespace shows no rows ("Some tables not counted").
              }
              if (mine !== generation) return;
            }
          };
          await Promise.all(Array.from({ length: ROW_COUNT_CONCURRENCY }, worker));
          if (get().workspaceId === id && mine === generation) set({ countingRows: false });
        };
        const promise = run();
        inflight = { workspaceId: id, promise };
        return promise;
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
