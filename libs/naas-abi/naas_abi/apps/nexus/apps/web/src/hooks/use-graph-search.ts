'use client';
import { useEffect, useState } from 'react';
import { authFetch, hasSession, useAuthStore } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';

export interface GraphSearchHit {
  uri: string; label: string; kind: 'class' | 'individual';
  class_uri: string; class_label: string; graph_uri: string; instance_count: number;
}

/** The query of a search: the term index's endpoint (#1737), the store's only for a graph
 *  not indexed yet (the server decides). */
export function graphSearchQuery(workspaceId: string, graphs: string[], classes: string[], query: string): string {
  const params = new URLSearchParams({ workspace_id: workspaceId, q: query.trim(), limit: '30' });
  graphs.forEach(uri => params.append('graph_uri', uri));
  classes.forEach(uri => params.append('class_uri', uri));
  return params.toString();
}

export const GRAPH_SEARCH_PATH = '/api/graph/terms/search';

/** Search objects directly; cancel and hide old results when the user or scope changes. */
export function useGraphSearch(workspaceId: string, graphs: string[], classes: string[], query: string) {
  const userId = useAuthStore(s => s.user?.id);
  const signedIn = useAuthStore(s => hasSession(s));
  const args = graphSearchQuery(workspaceId, graphs, classes, query);
  const key = JSON.stringify([userId, signedIn, args]);
  const enabled = query.trim().length >= 2;
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{key: string; results: GraphSearchHit[]; error: string | null; loading: boolean}>({key: '', results: [], error: null, loading: false});
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setState({key, results: [], error: null, loading: true});
    const timer = window.setTimeout(() => {
      void authFetch(`${getApiUrl()}${GRAPH_SEARCH_PATH}?${args}`, {signal: controller.signal})
        .then(async response => {
          if (!response.ok) throw new Error(response.status === 403 ? 'This graph selection is unavailable. Choose All Graphs to reset.' : 'Search could not load. Please try again.');
          const data = await response.json() as { results: GraphSearchHit[] };
          if (!controller.signal.aborted) setState({key, results: data.results, error: null, loading: false});
        }).catch((error: unknown) => {
          if (!controller.signal.aborted) setState({key, results: [], error: error instanceof Error ? error.message : 'Search could not load.', loading: false});
        });
    }, 250);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [key, args, enabled, attempt]);
  useEffect(() => {
    const refresh = () => setAttempt(value => value + 1);
    window.addEventListener('graph-cache-refresh', refresh);
    return () => window.removeEventListener('graph-cache-refresh', refresh);
  }, []);
  return {
    results: enabled && state.key === key ? state.results : [],
    error: enabled && state.key === key ? state.error : null,
    loading: enabled && (state.key !== key || state.loading),
    retry: () => setAttempt(value => value + 1),
  };
}

/** A page of the A-Z listing of individuals. */
export const INDIVIDUALS_PAGE = 50;

/**
 * The individuals of the graphs in view, A-Z by label, a page at a time, from the term index
 * (#1737): the sidebar's A-Z preview. `unindexed` when the index cannot list them yet.
 */
export function useIndividualsListing(workspaceId: string, graphs: string[], classes: string[], enabled: boolean) {
  const key = JSON.stringify([workspaceId, graphs, classes]);
  const [state, setState] = useState<{ key: string; items: GraphSearchHit[]; more: boolean; loading: boolean; error: string | null; unindexed: boolean }>({
    key: '', items: [], more: false, loading: false, error: null, unindexed: false,
  });
  const [pages, setPages] = useState({ key, count: 1 });
  const count = pages.key === key ? pages.count : 1;
  useEffect(() => {
    if (!enabled || !workspaceId) return;
    const controller = new AbortController();
    const [, picked, types] = JSON.parse(key) as [string, string[], string[]];
    const offset = (count - 1) * INDIVIDUALS_PAGE;
    setState((current) => (current.key === key ? { ...current, loading: true, error: null } : { key, items: [], more: false, loading: true, error: null, unindexed: false }));
    const params = new URLSearchParams({ workspace_id: workspaceId, q: '', kind: 'individual', limit: String(INDIVIDUALS_PAGE), offset: String(offset) });
    picked.forEach((uri) => params.append('graph_uri', uri));
    types.forEach((uri) => params.append('class_uri', uri));
    void authFetch(`${getApiUrl()}${GRAPH_SEARCH_PATH}?${params}`, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error('The individuals could not load.');
        const data = (await response.json()) as { results: GraphSearchHit[]; source?: string };
        if (controller.signal.aborted) return;
        setState((current) => ({
          key,
          items: offset ? [...(current.key === key ? current.items : []), ...data.results] : data.results,
          more: data.results.length === INDIVIDUALS_PAGE,
          loading: false,
          error: null,
          unindexed: data.source === 'unindexed',
        }));
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted)
          setState((current) => ({ ...current, key, loading: false, error: error instanceof Error ? error.message : 'The individuals could not load.' }));
      });
    return () => controller.abort();
  }, [key, count, enabled, workspaceId]);
  const current = state.key === key ? state : { key, items: [], more: false, loading: enabled, error: null, unindexed: false };
  return { ...current, loadMore: () => setPages({ key, count: count + 1 }) };
}
