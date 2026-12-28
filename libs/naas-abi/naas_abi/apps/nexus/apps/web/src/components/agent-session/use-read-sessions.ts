'use client';

/**
 * Sessions read one by one as the caller, for a page that shows them beside its own data (the
 * runs of a task, the coordinators, the Master). `undefined`: not read yet; `null`: the caller
 * may not read it, or it is not there.
 *
 * A session of `live` is read again from time to time, as its agent's values change: once it
 * is not live any more, one last time. A read that failed says nothing: it is done again.
 */
import { useEffect, useRef, useState } from 'react';
import { AgentSessionApiError, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession } from '@/lib/agent-sessions/types';

export const READ_AGAIN_MS = 20_000;

const keyOf = (ids: readonly string[]) => [...new Set(ids)].sort().join('\n');
const idsOf = (key: string) => (key ? key.split('\n') : []);
const isRefusal = (err: unknown) => err instanceof AgentSessionApiError && (err.status === 403 || err.status === 404);

export function useReadSessions(
  api: AgentSessionsApi,
  sessionIds: readonly string[],
  live: readonly string[] = [],
): ReadonlyMap<string, AgentSession | null> {
  const [read, setRead] = useState<ReadonlyMap<string, AgentSession | null>>(new Map());
  const known = useRef(read);
  known.current = read;
  const wasLive = useRef<ReadonlySet<string>>(new Set());
  /** The read of each session that has not ended: another session's change does not stop it. */
  const reading = useRef(new Map<string, AbortController>());
  /** The sessions to read again, as their last read failed. */
  const failed = useRef(new Set<string>());
  const key = keyOf(sessionIds);
  const liveKey = keyOf(live);

  useEffect(() => {
    const reads = reading.current;
    return () => {
      for (const controller of reads.values()) controller.abort();
      reads.clear();
    };
  }, [api]);

  useEffect(() => {
    /** Reads it now, in place of a read that has not ended. */
    const get = async (id: string) => {
      reading.current.get(id)?.abort();
      const controller = new AbortController();
      reading.current.set(id, controller);
      const { signal } = controller;
      const keep = (session: AgentSession | null) => setRead((map) => new Map(map).set(id, session));
      try {
        const session = await api.get(id, signal);
        if (signal.aborted) return;
        failed.current.delete(id);
        keep(session);
      } catch (err) {
        if (signal.aborted) return;
        // Read before: what it said stays, a refusal later is most often a restart.
        if (isRefusal(err)) {
          failed.current.delete(id);
          if (!known.current.has(id)) keep(null);
        } else {
          failed.current.add(id);
        }
      }
      reading.current.delete(id);
    };
    const ids = idsOf(key);
    const liveNow = new Set(idsOf(liveKey));
    for (const id of ids) {
      const session = known.current.get(id);
      const changed = liveNow.has(id) !== wasLive.current.has(id);
      const waits = reading.current.has(id) || failed.current.has(id);
      if (changed ? session !== null : session === undefined && !waits) void get(id);
    }
    wasLive.current = liveNow;
    if (ids.length === 0) return;
    const timer = setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      for (const id of ids) {
        if (reading.current.has(id)) continue;
        if (failed.current.has(id) || (liveNow.has(id) && known.current.get(id))) void get(id);
      }
    }, READ_AGAIN_MS);
    return () => clearInterval(timer);
  }, [api, key, liveKey]);
  return read;
}
