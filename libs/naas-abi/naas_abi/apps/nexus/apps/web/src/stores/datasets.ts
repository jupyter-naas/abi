'use client';

import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { createWorkspaceDatasetsApi, datasetsErrorText, type DatasetsApi } from '@/components/datasets/datasets-api';
import { withNamespaceAbout } from '@/components/datasets/datasets-model';
import { msg, type Text } from '@/i18n/message';
import type { DatasetInfo, DatasetNamespaceAbout, DatasetQueryResult } from '@/components/datasets/datasets-types';
import {
  FEATURE_LIST_TTL_MS,
  cachedFetch,
  defineWorkspaceList,
  peekList,
  prefetchList,
  readList,
} from '@/lib/feature-list-cache';
import { defineResource, onResourceSessionChange, pathUnder } from '@/lib/resource-cache';
import { authFetch } from './auth';
import { useWorkspaceStore } from './workspace';

export type {
  DatasetColumn,
  DatasetInfo,
  DatasetPartition,
  DatasetQueryResult,
  DatasetSnapshot,
} from '@/components/datasets/datasets-types';

/** A change under `/api/datasets` (create, upload, drop); a SQL query only reads. */
const changesDatasets = (path: string) => pathUnder(path, '/api/datasets') && !path.endsWith('/query');

/** A workspace's tables (`GET /api/datasets/?workspace_id=`), the page's and the sidebar's. */
export const DATASETS_LIST = defineWorkspaceList('datasets-list', FEATURE_LIST_TTL_MS.datasets, changesDatasets);

/** The row counts of a namespace's tables (`GET /api/datasets/rows`): each count reads them all. */
export const DATASET_ROWS = defineResource<{ workspaceId: string; namespace: string }>({
  name: 'dataset-rows',
  ttlMs: FEATURE_LIST_TTL_MS.datasetRows,
  key: ({ workspaceId, namespace }) => `${workspaceId}\u0000${namespace}`,
  backendCache: false,
  invalidatedBy: changesDatasets,
});

const parseList = (body: unknown): DatasetInfo[] => {
  const answer = body as { datasets?: DatasetInfo[]; namespaces?: DatasetNamespaceAbout[] } | null;
  return withNamespaceAbout(answer?.datasets ?? [], answer?.namespaces ?? []);
};
const parseRows = (body: unknown): Record<string, number> =>
  (body as { rows?: Record<string, number> } | null)?.rows ?? {};

/** The row counts held for each namespace of `datasets`, put on its tables (no request). */
function withHeldRows(workspaceId: string, datasets: DatasetInfo[]): DatasetInfo[] {
  let out = datasets;
  for (const namespace of new Set(datasets.map((t) => t.namespace))) {
    const held = peekList(DATASET_ROWS, { workspaceId, namespace }, parseRows);
    if (held) out = withRowCounts(out, namespace, held.data);
  }
  return out;
}

const listUrl = (workspaceId: string) => `/api/datasets/?${new URLSearchParams({ workspace_id: workspaceId })}`;

/** `GET /api/datasets/?workspace_id=` through the cache (search reads the same answer as the page). */
export function readDatasetsList(workspaceId: string): Promise<Response> {
  return readList(DATASETS_LIST, { workspaceId }, () => authFetch(listUrl(workspaceId)));
}

/** Warm a workspace's tables (rail hover); the counts follow when the page opens. */
export function prefetchDatasets(workspaceId: string): void {
  prefetchList(DATASETS_LIST, { workspaceId }, () => authFetch(listUrl(workspaceId)));
}

interface DatasetsState {
  datasets: DatasetInfo[];
  /** True only while there is no list to show for the workspace (never during a background refresh). */
  loading: boolean;
  /** A read in flight, shown list or not (the Refresh entry says it). */
  refreshing: boolean;
  /** A list of the workspace is shown (empty or not). */
  loaded: boolean;
  error: Text | null;
  /** The workspace the datasets (and the filters) belong to. */
  workspaceId: string | null;
  /** The namespaces folded in the sidebar: every other one is open (new ones too). */
  collapsedNamespaces: string[];
  /** The sidebar's namespace picker: none picked, every namespace. Not persisted. */
  namespaceFilter: string[];
  /** The sidebar's search (a table's name, its namespace or a column). Not persisted. */
  searchQuery: string;
  /** Shows the tables held at once; reads them (and their counts) again when old, or on `force`. */
  fetchDatasets: (workspaceId?: string | null, options?: { force?: boolean }) => Promise<void>;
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
      refreshing: false,
      loaded: false,
      error: null,
      workspaceId: null,
      collapsedNamespaces: [],
      namespaceFilter: [],
      searchQuery: '',

      fetchDatasets: (workspaceId, options) => {
        const id = requireWorkspaceId(workspaceId);
        const force = !!options?.force;
        if (!force && inflight?.workspaceId === id) return inflight.promise;
        const run = async () => {
          const mine = ++generation;
          const params = { workspaceId: id };
          // Another workspace: its own tables and no filter carried over.
          if (get().workspaceId !== id) {
            set({ workspaceId: id, datasets: [], loaded: false, namespaceFilter: [], searchQuery: '' });
          }
          // The tables (and counts) held show at once; a background read never empties them.
          const held = peekList(DATASETS_LIST, params, parseList);
          if (held) set({ datasets: withHeldRows(id, held.data), loaded: true, loading: false, error: null });
          else set({ loading: !get().loaded, error: null });
          let datasets: DatasetInfo[];
          if (held?.fresh && !force) {
            datasets = held.data;
            set({ refreshing: false });
          } else {
            set({ refreshing: true });
            try {
              datasets = await createWorkspaceDatasetsApi(id, cachedFetch(DATASETS_LIST, params, authFetch, { force })).list();
            } catch (error) {
              if (inflight?.workspaceId === id) inflight = null;
              if (get().workspaceId === id && mine === generation)
                set({
                  loading: false,
                  refreshing: false,
                  error: datasetsErrorText(error, msg('datasets.page.loadFailed')),
                });
              return;
            }
            if (get().workspaceId !== id || mine !== generation) return;
            // The rows counted for the previous list stay shown until their namespace is counted again.
            const previous = new Map(get().datasets.map((t) => [`${t.namespace}.${t.name}`, t.rows]));
            const kept = withHeldRows(id, datasets).map((t) => ({
              ...t,
              rows: t.rows ?? previous.get(`${t.namespace}.${t.name}`) ?? null,
            }));
            set({ datasets: kept, loaded: true, loading: false, refreshing: false });
          }
          // The list is in: a refresh from now on lists again (and drops these counts).
          if (inflight?.workspaceId === id) inflight = null;
          // Then the rows, namespace by namespace, without holding the list: a fresh count held is not asked again.
          const pending = [...new Set(datasets.map((t) => t.namespace))].filter(
            (namespace) => force || !peekList(DATASET_ROWS, { workspaceId: id, namespace }, parseRows)?.fresh,
          );
          const worker = async () => {
            for (let ns = pending.shift(); ns !== undefined; ns = pending.shift()) {
              try {
                const counts = await createWorkspaceDatasetsApi(
                  id,
                  cachedFetch(DATASET_ROWS, { workspaceId: id, namespace: ns }, authFetch, { force }),
                ).rows!(ns);
                if (get().workspaceId !== id || mine !== generation) return;
                set({ datasets: withRowCounts(get().datasets, ns, counts) });
              } catch {
                // Uncounted: the namespace shows no rows ("Some tables not counted").
              }
              if (mine !== generation) return;
            }
          };
          await Promise.all(Array.from({ length: ROW_COUNT_CONCURRENCY }, worker));
        };
        const promise = run();
        const call = { workspaceId: id, promise };
        inflight = call;
        // A run that never waited (the tables held were fresh) cleared nothing: done, it goes.
        void promise.finally(() => {
          if (inflight === call) inflight = null;
        });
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

// Another identity: nothing of the previous one is shown (the filters go with the workspace).
onResourceSessionChange(() => {
  inflight = null;
  generation += 1;
  useDatasetsStore.setState({
    datasets: [],
    workspaceId: null,
    loading: false,
    refreshing: false,
    loaded: false,
    error: null,
    namespaceFilter: [],
    searchQuery: '',
  });
});
