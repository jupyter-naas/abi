'use client';

/**
 * One coordinator's chat (or one of its threads' logs), kept up to date.
 *
 * It reads the newest page when it opens and at each `turn` (a change of a coordinator's chat
 * in the workspace's stream, or a sync), and merges it with the pages it holds. "Load older"
 * reads the page before the oldest entry.
 *
 * The unread mark: the read mark when the chat opened (`markAt`) stays while it is open, so
 * the "New" line stays above the first entry that was unread then. Once a page shows entries
 * after the stored read mark, the mark moves to the newest one (`POST .../read`): another
 * browser of the same person sees its count go to 0.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage } from '@/lib/work/api';
import { mergeEntries, newestEntry, type CoordinatorsApi, type LogEntry } from '@/lib/work/coordinators';

export interface CoordinatorChat {
  entries: LogEntry[] | null;
  more: boolean;
  /** The read mark when the chat opened: the "New" line goes above the first entry after it. */
  markAt: number | null;
  error: string | null;
  loadingOlder: boolean;
  loadOlder: () => void;
  /** Reads the newest page again, after an error. */
  retry: () => void;
  /** An entry a write gave back (a message sent): it shows at once. */
  note: (entry: LogEntry) => void;
}

export function useCoordinatorChat(
  api: CoordinatorsApi | null,
  workspaceId: string | null,
  key: string | null,
  threadId: number | null,
  turn: number,
): CoordinatorChat {
  const [entries, setEntries] = useState<LogEntry[] | null>(null);
  const [more, setMore] = useState(false);
  const [markAt, setMarkAt] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [tries, setTries] = useState(0);
  const retry = useCallback(() => setTries((n) => n + 1), []);
  const held = useRef<LogEntry[]>([]);
  const stored = useRef(0); // the read mark the service holds, as last heard
  const place = `${workspaceId ?? ''}|${key ?? ''}|${threadId ?? ''}`;
  const placeRef = useRef(place);
  placeRef.current = place;

  // Another chat: nothing of the last one stays.
  useEffect(() => {
    held.current = [];
    stored.current = 0;
    setEntries(null);
    setMore(false);
    setMarkAt(null);
    setError(null);
  }, [place]);

  const markRead = useCallback(
    (newest: number) => {
      if (!api || !workspaceId || !key || newest <= stored.current) return;
      stored.current = newest;
      // The person read it: a failure leaves the count, read again next time.
      api.markRead(workspaceId, key, newest, threadId).catch(() => {
        stored.current = 0;
      });
    },
    [api, workspaceId, key, threadId],
  );

  useEffect(() => {
    if (!api || !workspaceId || !key) return;
    const controller = new AbortController();
    const asked = place;
    api.log(workspaceId, key, { threadId }, controller.signal).then(
      (page) => {
        if (controller.signal.aborted || placeRef.current !== asked) return;
        const first = held.current.length === 0;
        held.current = mergeEntries(held.current, page.entries);
        setEntries(held.current);
        if (first) {
          setMore(page.more);
          setMarkAt(page.read_up_to);
        }
        stored.current = Math.max(stored.current, page.read_up_to);
        markRead(newestEntry(held.current));
        setError(null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, workspaceId, key, threadId, turn, tries, place, markRead]);

  const loadOlder = useCallback(() => {
    if (!api || !workspaceId || !key || held.current.length === 0) return;
    const asked = place;
    setLoadingOlder(true);
    api
      .log(workspaceId, key, { threadId, before: held.current[0].id })
      .then(
        (page) => {
          if (placeRef.current !== asked) return;
          held.current = mergeEntries(page.entries, held.current);
          setEntries(held.current);
          setMore(page.more);
        },
        (err: unknown) => setError(errorMessage(err)),
      )
      .finally(() => setLoadingOlder(false));
  }, [api, workspaceId, key, threadId, place]);

  const note = useCallback(
    (entry: LogEntry) => {
      held.current = mergeEntries(held.current, [entry]);
      setEntries(held.current);
      markRead(entry.id);
    },
    [markRead],
  );

  return { entries, more, markAt, error, loadingOlder, loadOlder, retry, note };
}
