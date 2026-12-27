'use client';

import { useWorkspaceStore } from '@/stores/workspace';
import { msg, UserError, type MessageKey, type Text } from '@/i18n/message';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { authFetch, useAuthStore } from './auth';
import { getApiUrl } from '@/lib/config';
import { WEB_ENGINE_IDS } from '@/lib/search-scopes';

export type SourceCategory = 'public' | 'private' | 'custom';

/**
 * The Web scope queries only the engines `/api/search/web` implements
 * (`WEB_ENGINES`), and of those only the ones the workspace allows. Private
 * sources (conversations, files, graph, ontology) have their own scopes.
 */
export { WEB_ENGINE_IDS };

export interface SearchSource {
  id: string;
  name: string;
  category: SourceCategory;
  icon: string; // lucide icon name
  enabled: boolean;
  /** Older browsers stored an English one; the page shows `sourceDescription` instead. */
  description?: string;
  // For API-based sources
  apiEndpoint?: string;
  apiKeyConfigKey?: string; // key in config.yaml or env
  // For custom sources
  dataType?: string; // e.g., 'contacts', 'projects'
  schema?: Record<string, string>; // field definitions
}

export interface SearchResult {
  id: string;
  sourceId: string;
  title: string;
  snippet: string;
  url?: string;
  metadata?: Record<string, unknown>;
  relevance?: number;
}

export interface SearchState {
  // Available sources
  sources: SearchSource[];
  /** Engines the current workspace allows (Settings → Search); null until known. */
  allowedEngineIds: string[] | null;
  setAllowedEngines: (ids: string[]) => void;
  
  // Search state
  query: string;
  results: SearchResult[];
  loading: boolean;
  /** Why every engine failed: an engine's message (`UserError`), the browser's, else the catalog's. */
  error: Text | null;
  
  // Recent searches
  recentSearches: string[];
  
  // Expanded categories in sidebar
  expandedCategories: SourceCategory[];
  
  // Actions
  setQuery: (query: string) => void;
  toggleSource: (sourceId: string) => void;
  toggleCategory: (category: SourceCategory) => void;
  addCustomSource: (source: Omit<SearchSource, 'id' | 'category'>) => void;
  removeCustomSource: (sourceId: string) => void;
  updateSource: (sourceId: string, updates: Partial<SearchSource>) => void;
  
  // Search actions
  search: (query: string) => Promise<void>;
  clearResults: () => void;
  addRecentSearch: (query: string) => void;
  clearRecentSearches: () => void;
}

// Default public sources
const defaultPublicSources: SearchSource[] = [
  {
    id: 'wikipedia',
    name: 'Wikipedia',
    category: 'public',
    icon: 'BookOpen',
    enabled: false, // the query leaves Nexus: off until switched on
  },
  {
    id: 'duckduckgo',
    name: 'DuckDuckGo',
    category: 'public',
    icon: 'Search',
    enabled: false, // the query leaves Nexus: off until switched on
  },
  {
    id: 'google',
    name: 'Google',
    category: 'public',
    icon: 'Globe',
    enabled: false,
    apiKeyConfigKey: 'GOOGLE_API_KEY',
  },
  {
    id: 'brave',
    name: 'Brave Search',
    category: 'public',
    icon: 'Shield',
    enabled: false,
    apiKeyConfigKey: 'BRAVE_API_KEY',
  },
];

// Default private sources
const defaultPrivateSources: SearchSource[] = [
  {
    id: 'conversations',
    name: 'Conversations',
    category: 'private',
    icon: 'MessageSquare',
    enabled: true,
  },
  {
    id: 'files',
    name: 'Files',
    category: 'private',
    icon: 'FileCode',
    enabled: true,
  },
  {
    id: 'knowledge-graph',
    name: 'Knowledge Graph',
    category: 'private',
    icon: 'GitBranch',
    enabled: true,
  },
  {
    id: 'ontology',
    name: 'Ontology',
    category: 'private',
    icon: 'Network',
    enabled: true,
  },
];

// Example custom sources
const defaultCustomSources: SearchSource[] = [
  {
    id: 'contacts',
    name: 'Contacts',
    category: 'custom',
    icon: 'Users',
    enabled: false,
    dataType: 'contacts',
  },
];

/** The sources whose description the web app gives (`search.sources.<id>`). */
const SOURCE_TEXT_IDS = ['wikipedia', 'duckduckgo', 'google', 'brave', 'conversations', 'files', 'knowledge-graph', 'ontology', 'contacts'];

/** What a source searches, in the page's language; a custom source's own description otherwise. */
export function sourceDescription(source: Pick<SearchSource, 'id' | 'description'>): Text | undefined {
  if (SOURCE_TEXT_IDS.includes(source.id)) return msg(`search.sources.${source.id}` as MessageKey);
  return source.description;
}

/** Engines queried at once by a single search. */
export const SEARCH_ENGINE_CONCURRENCY = 4;

// Each search bumps the generation; only the latest may commit results, errors
// or the loading flag. Changing the query, engines or workspace (or clearing)
// invalidates and aborts the one in flight.
let searchGen = 0;
let searchAbort: AbortController | null = null;

const invalidateSearch = (): void => {
  searchAbort?.abort();
  searchAbort = null;
  searchGen += 1;
};

/** Runs `run` over `items` with at most `limit` in flight; results keep input order. */
export async function mapSettledWithConcurrency<T, R>(
  items: readonly T[],
  limit: number,
  run: (item: T) => Promise<R>,
): Promise<PromiseSettledResult<R>[]> {
  const settled: PromiseSettledResult<R>[] = new Array(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const index = next++;
      try {
        settled[index] = { status: 'fulfilled', value: await run(items[index]) };
      } catch (reason) {
        settled[index] = { status: 'rejected', reason };
      }
    }
  };
  await Promise.all(Array.from({ length: Math.min(Math.max(1, limit), items.length) }, worker));
  return settled;
}

export const useSearchStore = create<SearchState>()(
  persist(
    (set, get) => ({
      // Initial state
      sources: [...defaultPublicSources, ...defaultPrivateSources, ...defaultCustomSources],
      allowedEngineIds: null,
      // A workspace change can forbid an engine: forget the last query so it reruns without it.
      setAllowedEngines: (ids) => {
        if (get().allowedEngineIds?.join() === ids.join()) return;
        invalidateSearch();
        set({ allowedEngineIds: ids, query: '', results: [], loading: false });
      },
      query: '',
      results: [],
      loading: false,
      error: null,
      recentSearches: [],
      expandedCategories: ['public', 'private'],

      // Query
      setQuery: (query) => set({ query }),

      // Toggle source enabled/disabled
      // Results depend on the engines: forget the last query so the next search reruns.
      toggleSource: (sourceId) => {
        invalidateSearch();
        set((state) => ({
          sources: state.sources.map((s) =>
            s.id === sourceId ? { ...s, enabled: !s.enabled } : s
          ),
          query: '',
          results: [],
          loading: false,
        }));
      },

      // Toggle category expansion in sidebar
      toggleCategory: (category) =>
        set((state) => ({
          expandedCategories: state.expandedCategories.includes(category)
            ? state.expandedCategories.filter((c) => c !== category)
            : [...state.expandedCategories, category],
        })),

      // Add custom source
      addCustomSource: (source) =>
        set((state) => ({
          sources: [
            ...state.sources,
            {
              ...source,
              id: `custom-${Date.now()}`,
              category: 'custom',
            },
          ],
        })),

      // Remove custom source
      removeCustomSource: (sourceId) =>
        set((state) => ({
          sources: state.sources.filter(
            (s) => s.id !== sourceId || s.category !== 'custom'
          ),
        })),

      // Update source
      updateSource: (sourceId, updates) =>
        set((state) => ({
          sources: state.sources.map((s) =>
            s.id === sourceId ? { ...s, ...updates } : s
          ),
        })),

      // Perform search across enabled sources
      search: async (query) => {
        if (!query.trim()) {
          invalidateSearch();
          set({ results: [], error: null, loading: false });
          return;
        }

        searchAbort?.abort();
        const abort = new AbortController();
        searchAbort = abort;
        const gen = ++searchGen;
        const workspaceId = useWorkspaceStore.getState().currentWorkspaceId;
        const analyticsSession = typeof window === 'undefined' ? null : useAuthStore.getState();
        const analyticsPath = typeof window === 'undefined' ? '' : window.location.pathname;
        const isCurrent = () =>
          gen === searchGen && useWorkspaceStore.getState().currentWorkspaceId === workspaceId;

        set({ loading: true, error: null, query });
        get().addRecentSearch(query);

        const allowed = get().allowedEngineIds ?? WEB_ENGINE_IDS;
        const enabledSources = get().sources.filter((s) => s.enabled && allowed.includes(s.id));
        const settled = await mapSettledWithConcurrency(enabledSources, SEARCH_ENGINE_CONCURRENCY, (source) =>
          searchSource(source, query, { workspaceId, signal: abort.signal })
        );
        if (gen !== searchGen) return;
        if (!isCurrent()) {
          // Workspace switched under us: drop the results without a newer search to wait for.
          set({ results: [], loading: false });
          return;
        }

        // Source order first, then the stable relevance sort, as before.
        const results: SearchResult[] = [];
        settled.forEach((outcome, index) => {
          if (outcome.status === 'fulfilled') {
            results.push(...outcome.value);
          } else {
            console.error(`Search failed for source ${enabledSources[index].id}:`, outcome.reason);
          }
        });
        results.sort((a, b) => (b.relevance || 0) - (a.relevance || 0));

        const failed = settled.filter((o) => o.status === 'rejected');
        const allFailed = settled.length > 0 && failed.length === settled.length;
        const reason = allFailed ? (failed[0] as PromiseRejectedResult).reason : null;
        set({
          results,
          loading: false,
          error: allFailed
            ? reason instanceof UserError ? reason.text : reason instanceof Error ? reason.message : msg('search.web.failed')
            : null,
        });
        if (settled.length && analyticsSession?.csrfToken && analyticsSession.user) {
          void import('@/lib/analytics-tracking').then(({ trackEvent }) => {
            const current = useAuthStore.getState();
            if (current.csrfToken !== analyticsSession.csrfToken || current.user?.id !== analyticsSession.user?.id) return;
            trackEvent(allFailed ? 'error_seen' : 'search_performed', {
              workspace_id: workspaceId ?? undefined,
              page_path: analyticsPath,
            });
          }).catch(() => undefined);
        }
      },

      clearResults: () => {
        invalidateSearch();
        set({ results: [], query: '', loading: false });
      },

      addRecentSearch: (query) =>
        set((state) => {
          const filtered = state.recentSearches.filter((q) => q !== query);
          return {
            recentSearches: [query, ...filtered].slice(0, 10),
          };
        }),

      clearRecentSearches: () => set({ recentSearches: [] }),
    }),
    {
      name: 'nexus-search',
      // v1: web engines start off (the Web scope sends the query outside Nexus).
      // v2: descriptions are no longer stored; the page says them in its language (`sourceDescription`).
      version: 2,
      migrate: (persisted, version) => {
        const state = persisted as Partial<SearchState>;
        if (version < 1 && Array.isArray(state.sources)) {
          state.sources = state.sources.map((s) => (WEB_ENGINE_IDS.includes(s.id) ? { ...s, enabled: false } : s));
        }
        if (version < 2 && Array.isArray(state.sources)) {
          state.sources = state.sources.map(({ description: _stored, ...source }) => source);
        }
        return state as SearchState;
      },
      partialize: (state) => ({
        sources: state.sources,
        recentSearches: state.recentSearches,
        expandedCategories: state.expandedCategories,
      }),
    }
  )
);

// Helper function to search a specific source
async function searchSource(
  source: SearchSource,
  query: string,
  context: { workspaceId: string | null; signal: AbortSignal }
): Promise<SearchResult[]> {
  const baseUrl = getApiUrl();

  // Route to appropriate search handler
  switch (source.id) {
    case 'google':
    case 'brave':
    case 'duckduckgo':
    case 'wikipedia':
      // Web search API: through an engine the workspace offers, so always naming it.
      if (!context.workspaceId) return [];
      const webResponse = await authFetch(`${baseUrl}/api/search/web`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          workspace_id: context.workspaceId,
          query,
          engine: source.id,
        }),
        signal: context.signal,
      });
      if (!webResponse.ok) {
        throw new UserError(msg('search.web.engineFailed', { status: webResponse.status }));
      }
      const webData = await webResponse.json();
      return (webData.results || []).map((r: Record<string, unknown>) => ({
        ...r,
        sourceId: source.id,
      }));

    case 'conversations':
    case 'files':
    case 'knowledge-graph':
    case 'ontology':
      // Private search API
      const privateResponse = await authFetch(`${baseUrl}/api/search/private`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          query,
          source: source.id,
          workspace_id: context.workspaceId,
        }),
        signal: context.signal,
      });
      if (!privateResponse.ok) {
        throw new UserError(msg('search.web.privateFailed', { status: privateResponse.status }));
      }
      const privateData = await privateResponse.json();
      return (privateData.results || []).map((r: Record<string, unknown>) => ({
        ...r,
        sourceId: source.id,
      }));

    default:
      // Custom source - use generic endpoint
      if (source.apiEndpoint) {
        const customResponse = await fetch(source.apiEndpoint, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query }),
          signal: context.signal,
        });
        if (!customResponse.ok) {
          throw new UserError(msg('search.web.customFailed', { status: customResponse.status }));
        }
        const customData = await customResponse.json();
        return (customData.results || []).map((r: Record<string, unknown>) => ({
          ...r,
          sourceId: source.id,
        }));
      }
      return [];
  }
}

// Selector helpers
export const selectPublicSources = (state: SearchState) =>
  state.sources.filter((s) => s.category === 'public');

export const selectPrivateSources = (state: SearchState) =>
  state.sources.filter((s) => s.category === 'private');

export const selectCustomSources = (state: SearchState) =>
  state.sources.filter((s) => s.category === 'custom');

export const selectWebEngines = (state: SearchState) =>
  state.sources.filter((s) => WEB_ENGINE_IDS.includes(s.id));

export const selectEnabledSources = (state: SearchState) =>
  state.sources.filter((s) => s.enabled);
