'use client';
import { useEffect, useState } from 'react';
import { authFetch, hasSession, useAuthStore } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import { errorText, msg, UserError, useText, type Message } from '@/i18n/message';
import { readGraph } from '@/hooks/use-graph-request';
import { explorerRequest, type KnowledgeGraphTarget } from '@/lib/graph-explorer';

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
  const text = useText();
  const userId = useAuthStore(s => s.user?.id);
  const signedIn = useAuthStore(s => hasSession(s));
  const args = graphSearchQuery(workspaceId, graphs, classes, query);
  const key = JSON.stringify([userId, signedIn, args]);
  const enabled = query.trim().length >= 2;
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{key: string; results: GraphSearchHit[]; error: Message | null; loading: boolean}>({key: '', results: [], error: null, loading: false});
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    setState({key, results: [], error: null, loading: true});
    const timer = window.setTimeout(() => {
      void authFetch(`${getApiUrl()}${GRAPH_SEARCH_PATH}?${args}`, {signal: controller.signal})
        .then(async response => {
          if (!response.ok) throw new UserError(response.status === 403 ? msg('shell.sidebar.graph.request.unavailable') : msg('shell.sidebar.graph.search.failed'));
          const data = await response.json() as { results: GraphSearchHit[] };
          if (!controller.signal.aborted) setState({key, results: data.results, error: null, loading: false});
        }).catch((error: unknown) => {
          if (!controller.signal.aborted) setState({key, results: [], error: errorText(error, msg('shell.sidebar.graph.search.failedShort')), loading: false});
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
    error: enabled && state.key === key && state.error ? text(state.error) : null,
    loading: enabled && (state.key !== key || state.loading),
    retry: () => setAttempt(value => value + 1),
  };
}

/** A page of the A-Z listing of individuals. */
export const INDIVIDUALS_PAGE = 50;

type ListingPage = { results: GraphSearchHit[]; more: boolean; source?: string };
type Listing = { items: GraphSearchHit[]; more: boolean; unindexed: boolean; count: number };

/** The pages already read, per scope: the sidebar's preview and the Instances table share
 *  them, so opening one after the other reads nothing again. A refresh forgets them. */
const listings = new Map<string, Listing>();
const reading = new Map<string, Promise<ListingPage>>();
if (typeof window !== 'undefined') {
  // Refresh, a graph or an individual made or deleted (`graph-list-update`), an instance saved:
  // the next listing is read again (after a save, the one on screen stays).
  for (const event of ['graph-cache-refresh', 'graph-list-update', 'graph-cache-revalidate'])
    window.addEventListener(event, () => { listings.clear(); reading.clear(); });
}

/** One page of the listing. The term index is a workspace's, and keeps one class per
 *  individual: the platform's graphs, an organization's, a class's individuals and those a search
 *  finds are the Explorer's to page. */
async function fetchListingPage(target: KnowledgeGraphTarget, graphs: string[], classes: string[], search: string, offset: number): Promise<ListingPage> {
  if (target.scope !== 'workspace' || classes.length > 0 || search) {
    const read = explorerRequest(target, 'instances', { graph_uris: graphs, class_uris: classes, search, offset, limit: INDIVIDUALS_PAGE });
    const page = await readGraph<{ items: Omit<GraphSearchHit, 'kind' | 'instance_count'>[]; has_more: boolean }>(
      read.endpoint, JSON.stringify(read.body), new AbortController().signal,
    );
    return { results: page.items.map((item) => ({ ...item, kind: 'individual', instance_count: 0 })), more: page.has_more };
  }
  const params = new URLSearchParams({ workspace_id: target.workspaceId, q: '', kind: 'individual', limit: String(INDIVIDUALS_PAGE), offset: String(offset) });
  graphs.forEach((uri) => params.append('graph_uri', uri));
  const response = await authFetch(`${getApiUrl()}${GRAPH_SEARCH_PATH}?${params}`);
  if (!response.ok) throw new UserError(msg('shell.sidebar.graph.listing.failed'));
  const data = (await response.json()) as Omit<ListingPage, 'more'>;
  return { ...data, more: data.results.length === INDIVIDUALS_PAGE };
}

function readListingPage(target: KnowledgeGraphTarget, graphs: string[], classes: string[], search: string, offset: number, signal: AbortSignal): Promise<ListingPage> {
  const id = JSON.stringify([target, graphs, classes, search, offset]);
  let pending = reading.get(id);
  if (!pending) {
    // Shared by every reader of the page: no one reader's abort cancels it.
    pending = fetchListingPage(target, graphs, classes, search, offset);
    reading.set(id, pending);
    pending.finally(() => reading.delete(id)).catch(() => undefined);
  }
  return new Promise((resolve, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')));
    pending!.then(resolve, reject);
  });
}

/**
 * The individuals of the graphs in view, A-Z by label, a page at a time, from the term index
 * (#1737) or the Explorer: the sidebar's A-Z preview and the Knowledge graph's Instances
 * tables. `unindexed` when the index cannot list them yet.
 */
export function useIndividualsListing(target: KnowledgeGraphTarget, graphs: string[], classes: string[], enabled: boolean, search = '') {
  const text = useText();
  const userId = useAuthStore((s) => s.user?.id);
  const key = JSON.stringify([target, graphs, classes, search, userId]);
  const [state, setState] = useState<{ key: string; items: GraphSearchHit[]; more: boolean; loading: boolean; error: Message | null; unindexed: boolean }>(() => {
    const saved = listings.get(key);
    return saved ? { key, items: saved.items, more: saved.more, loading: false, error: null, unindexed: saved.unindexed } : { key: '', items: [], more: false, loading: false, error: null, unindexed: false };
  });
  const [pages, setPages] = useState(() => ({ key, count: listings.get(key)?.count ?? 1 }));
  const count = pages.key === key ? pages.count : listings.get(key)?.count ?? 1;
  // The first page is read again (the pages read were forgotten above).
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const refresh = () => {
      setPages({ key, count: 1 });
      setAttempt((value) => value + 1);
    };
    window.addEventListener('graph-cache-refresh', refresh);
    window.addEventListener('graph-list-update', refresh);
    return () => {
      window.removeEventListener('graph-cache-refresh', refresh);
      window.removeEventListener('graph-list-update', refresh);
    };
  }, [key]);
  useEffect(() => {
    if (!enabled) return;
    const saved = listings.get(key);
    if (saved && saved.count >= count) {
      setState({ key, items: saved.items, more: saved.more, loading: false, error: null, unindexed: saved.unindexed });
      return;
    }
    // The pages before were forgotten (an instance saved): from the first again.
    if (count > 1 && !saved) {
      setPages({ key, count: 1 });
      return;
    }
    const controller = new AbortController();
    const [scope, picked, types, words] = JSON.parse(key) as [KnowledgeGraphTarget, string[], string[], string];
    const offset = (count - 1) * INDIVIDUALS_PAGE;
    setState((current) => (current.key === key ? { ...current, loading: true, error: null } : { key, items: [], more: false, loading: true, error: null, unindexed: false }));
    readListingPage(scope, picked, types, words, offset, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) return;
        const before = offset ? listings.get(key)?.items ?? [] : [];
        const next: Listing = { items: [...before, ...data.results], more: data.more, unindexed: data.source === 'unindexed', count };
        listings.set(key, next);
        setState({ key, items: next.items, more: next.more, loading: false, error: null, unindexed: next.unindexed });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted)
          setState((current) => ({ ...current, key, loading: false, error: errorText(error, msg('shell.sidebar.graph.listing.failed')) }));
      });
    return () => controller.abort();
  }, [key, count, enabled, attempt]);
  const current = state.key === key ? state : { key, items: [], more: false, loading: enabled, error: null, unindexed: false };
  return { ...current, error: current.error ? text(current.error) : null, loadMore: () => setPages({ key, count: count + 1 }), retry: () => setAttempt((value) => value + 1) };
}
