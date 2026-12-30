'use client';

/**
 * The reads of the Changes tab, each kept up to date by the workspace's change stream:
 *
 * - the landing and the pull request (`GET /tasks/{id}/landing`): read again when a change names
 *   the task's `task_landings` or `pull_requests` document, and on each `sync`;
 * - the review rounds (`GET /tasks/{id}/rounds`): read again when a change names the task;
 * - the diff (`GET /tasks/{id}/changes`): read when the round choice changes, and when the person
 *   asks. A live read would move the lines under a person's selection: when the pull request's
 *   head is newer than the diff's, the tab says so and offers the read.
 *
 * And the draft comments, kept in the browser (local storage) until they are sent.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useWorkEvents } from '@/components/work/workspace-work';
import { errorMessage, isWorkError, type WorkApi } from '@/lib/work/api';
import {
  NO_DRAFTS,
  draftsKey,
  landingChangeReads,
  readDrafts,
  taskChangeNames,
  writeDrafts,
  type DraftStorage,
  type Drafts,
} from '@/lib/work/task-changes';
import type { Round, TaskDiff, TaskLandingState } from '@/lib/work/types';

/** Changes that come within this time share one read. */
export const CHANGES_READ_DELAY_MS = 300;

function useSoon(read: () => void) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  return useCallback(() => {
    if (timer.current) return;
    timer.current = setTimeout(() => {
      timer.current = null;
      read();
    }, CHANGES_READ_DELAY_MS);
  }, [read]);
}

export interface Read<T> {
  value: T | null;
  error: string | null;
  /** The caller may not read it (a 403): the tab says so in place of it. */
  refused: boolean;
  loading: boolean;
  reload: () => void;
}

/** One read of `load`, again on `reload`; an older answer never replaces a newer one. */
function useRead<T>(load: ((signal: AbortSignal) => Promise<T>) | null, onError?: (error: unknown) => boolean): Read<T> {
  const [value, setValue] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refused, setRefused] = useState(false);
  const [loading, setLoading] = useState(false);
  const [reads, setReads] = useState(0);
  const reload = useCallback(() => setReads((n) => n + 1), []);
  useEffect(() => {
    if (!load) return;
    const controller = new AbortController();
    setLoading(true);
    load(controller.signal).then(
      (read) => {
        if (controller.signal.aborted) return;
        setValue(read);
        setError(null);
        setRefused(false);
        setLoading(false);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setLoading(false);
        if (onError?.(err)) return;
        setRefused(isWorkError(err, 'forbidden'));
        setError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [load, reads]); // eslint-disable-line react-hooks/exhaustive-deps
  return { value, error, refused, loading, reload };
}

export function useLanding(api: WorkApi | null, taskId: number, projectId: number): Read<TaskLandingState> {
  const load = useMemo(() => api && ((signal: AbortSignal) => api.landing(taskId, signal)), [api, taskId]);
  const read = useRead(load);
  const soon = useSoon(read.reload);
  useWorkEvents((event) => {
    if (event.type === 'sync') return read.reload();
    if (landingChangeReads(event.change, taskId, projectId)) soon();
  });
  return read;
}

export function useRounds(api: WorkApi, taskId: number, projectId: number): Read<{ items: Round[] }> {
  const load = useCallback((signal: AbortSignal) => api.rounds(taskId, signal), [api, taskId]);
  const read = useRead(load);
  const soon = useSoon(read.reload);
  useWorkEvents((event) => {
    if (event.type === 'sync') return read.reload();
    if (taskChangeNames(event.change, taskId, projectId)) soon();
  });
  return read;
}

/**
 * The diff, all of it or since round `since`. A 422 for a round (its head is no longer on the
 * branch: it was rebased or made again; or the round has no head, or is not there) calls
 * `onRoundGone` with the API's reason: the tab says it, and shows the whole diff.
 */
export function useDiff(
  api: WorkApi,
  taskId: number,
  since: number | null,
  onRoundGone: (since: number, reason: string) => void,
): Read<TaskDiff> {
  const load = useCallback((signal: AbortSignal) => api.changes(taskId, since, signal), [api, taskId, since]);
  const gone = useRef(onRoundGone);
  gone.current = onRoundGone;
  return useRead(load, (error) => {
    if (since !== null && isWorkError(error, 'invalid')) {
      gone.current(since, errorMessage(error));
      return true;
    }
    return false;
  });
}

function browserStorage(): DraftStorage | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage;
  } catch {
    return null;
  }
}

/** The task's draft review, kept in the browser until it is sent. */
export function useDrafts(workspaceId: string, taskId: number, storage: DraftStorage | null = browserStorage()) {
  const key = draftsKey(workspaceId, taskId);
  const [state, setState] = useState<{ key: string; drafts: Drafts }>(() => ({ key, drafts: readDrafts(storage, key) }));
  const drafts = state.key === key ? state.drafts : readDrafts(storage, key);
  const store = useRef(storage);
  store.current = storage;
  useEffect(() => {
    setState((kept) => (kept.key === key ? kept : { key, drafts: readDrafts(store.current, key) }));
  }, [key]);
  const update = useCallback(
    (change: Drafts | ((drafts: Drafts) => Drafts)) => {
      setState((kept) => {
        const current = kept.key === key ? kept.drafts : readDrafts(store.current, key);
        const next = typeof change === 'function' ? change(current) : change;
        writeDrafts(store.current, key, next);
        return { key, drafts: next };
      });
    },
    [key],
  );
  const clear = useCallback(() => update(NO_DRAFTS), [update]);
  return { drafts, update, clear };
}

/** An id for a draft, or a send's idempotency key. */
export function newId(): string {
  const crypto = globalThis.crypto as Crypto | undefined;
  if (crypto && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}
