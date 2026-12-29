'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { authFetch, hasSession, useAuthStore } from '@/stores/auth';
import { getApiUrl } from '@/lib/config';
import { GraphReadCache } from '@/lib/graph-request-cache';
import { errorText, msg, UserError, useText, type Message } from '@/i18n/message';

const cache = new GraphReadCache();
const GRAPH_CACHE_REVALIDATE = 'graph-cache-revalidate';
const UNAVAILABLE = msg('shell.sidebar.graph.request.unavailable');
const requestKey = (endpoint: string, payload: string) =>
  JSON.stringify([getApiUrl(), useAuthStore.getState().user?.id, endpoint, payload]);
const cacheable = (endpoint: string) => /^(admin\/|me\/|organizations\/[^/]+\/)?explorer\//.test(endpoint);

useAuthStore.subscribe((state, previous) => {
  if (state.user?.id !== previous.user?.id || hasSession(state) !== hasSession(previous)) cache.clear();
});
if (typeof window !== 'undefined') {
  window.addEventListener('graph-cache-refresh', () => cache.clear());
  window.addEventListener('graph-list-update', () => cache.clear());
  window.addEventListener(GRAPH_CACHE_REVALIDATE, () => cache.clear());
}

/**
 * After an edit the page itself made (an instance saved): every read on screen is read again
 * in the background, its current data kept until the new lands, so nothing flashes to a
 * loader. `graph-cache-refresh` (Refresh, a recount) reloads them from scratch.
 */
export function revalidateGraphReads() {
  window.dispatchEvent(new Event(GRAPH_CACHE_REVALIDATE));
}

/**
 * What to show of a failed graph read: its `UserError` (a selection that is unavailable), else
 * "Could not load graph data". Messages of `shell.sidebar.graph.request`, in the root catalog:
 * the shell's sidebar reads graphs too. Show it with `useText()`.
 */
export function graphErrorText(error: unknown): Message {
  return errorText(error, msg('shell.sidebar.graph.request.failed'));
}

/** Only Explorer reads (a workspace's, an organization's, the platform's or the person's own) are cached, with the full workspace/filter/page and current user in the key. */
export async function readGraph<T>(endpoint: string, payload: string, signal: AbortSignal, force = false): Promise<T> {
  const key = requestKey(endpoint, payload);
  if (force) cache.delete(key);
  const saved = cacheable(endpoint) ? cache.get<T>(key) : undefined;
  if (saved !== undefined) return saved;
  const generation = cache.generation;
  const response = await authFetch(`${getApiUrl()}/api/graph/${endpoint}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: payload, signal,
  });
  if (!response.ok) {
    if (response.status === 401 || response.status === 403) cache.clear();
    throw new UserError(response.status === 403
      ? UNAVAILABLE
      : msg('shell.sidebar.graph.request.failed'));
  }
  const data = await response.json() as T;
  if (cacheable(endpoint) && !signal.aborted) cache.set(key, data, generation);
  return data;
}

/** Read-only graph POST requests, scoped to their parameters even during rapid navigation. */
export function useGraphRequest<T>(endpoint: string, body: object, enabled = true) {
  const text = useText();
  const userId = useAuthStore(state => state.user?.id);
  const payload = JSON.stringify(body);
  const key = JSON.stringify([userId, endpoint, payload]);
  const [attempt, setAttempt] = useState(0);
  // A silent refresh keeps showing the current data until the new response lands.
  const silentRef = useRef(false);
  const [result, setResult] = useState<{ key: string; data: T | null; error: Message | null; loading: boolean }>({ key, data: null, error: null, loading: true });
  const saved = enabled && cacheable(endpoint) ? cache.get<T>(requestKey(endpoint, payload)) : undefined;

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    let active = true;
    const cached = cacheable(endpoint) ? cache.get<T>(requestKey(endpoint, payload)) : undefined;
    if (cached !== undefined) {
      setResult({ key, data: cached, error: null, loading: false });
      return;
    }
    const silent = silentRef.current;
    silentRef.current = false;
    if (!silent) setResult({ key, data: null, error: null, loading: true });
    void readGraph<T>(endpoint, payload, controller.signal).then(data => {
      if (active) setResult({ key, data, error: null, loading: false });
    }).catch((error: unknown) => {
      if (active && !silent) setResult({ key, data: null, error: graphErrorText(error), loading: false });
    });
    return () => { active = false; controller.abort(); };
  }, [endpoint, payload, key, attempt, enabled]);

  const retry = useCallback(() => {
    cache.delete(requestKey(endpoint, payload));
    setResult({ key, data: null, error: null, loading: true });
    setAttempt(value => value + 1);
  }, [endpoint, payload, key]);
  const refresh = useCallback(() => {
    cache.delete(requestKey(endpoint, payload));
    silentRef.current = true;
    setAttempt(value => value + 1);
  }, [endpoint, payload]);
  useEffect(() => {
    if (!enabled || !cacheable(endpoint)) return;
    window.addEventListener('graph-cache-refresh', retry);
    window.addEventListener('graph-list-update', retry);
    window.addEventListener(GRAPH_CACHE_REVALIDATE, refresh);
    return () => {
      window.removeEventListener('graph-cache-refresh', retry);
      window.removeEventListener('graph-list-update', retry);
      window.removeEventListener(GRAPH_CACHE_REVALIDATE, refresh);
    };
  }, [enabled, endpoint, retry, refresh]);
  const failed = enabled && saved === undefined && result.key === key ? result.error : null;
  return {
    data: enabled ? saved ?? (result.key === key ? result.data : null) : null,
    error: failed ? text(failed) : null,
    /** The server refused the selection: it does not exist, or is not the caller's to read. */
    unavailable: failed?.key === UNAVAILABLE.key,
    loading: enabled && saved === undefined && (result.key !== key || result.loading),
    retry,
    refresh,
  };
}
