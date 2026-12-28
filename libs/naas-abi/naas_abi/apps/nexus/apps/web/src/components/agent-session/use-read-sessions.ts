'use client';

/**
 * Sessions read one by one as the caller, for a page that shows them beside its own data (the
 * runs of a task, the coordinators, the Master). `undefined`: not read yet; `null`: the caller
 * may not read it, or it could not be read.
 *
 * A session of `live` is read again from time to time, as its agent's values change: once it
 * is not live any more, one last time.
 */
import { useEffect, useRef, useState } from 'react';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession } from '@/lib/agent-sessions/types';

export const READ_AGAIN_MS = 20_000;

const keyOf = (ids: readonly string[]) => [...new Set(ids)].sort().join('\n');
const idsOf = (key: string) => (key ? key.split('\n') : []);

export function useReadSessions(
  api: AgentSessionsApi,
  sessionIds: readonly string[],
  live: readonly string[] = [],
): ReadonlyMap<string, AgentSession | null> {
  const [read, setRead] = useState<ReadonlyMap<string, AgentSession | null>>(new Map());
  const known = useRef(read);
  known.current = read;
  const wasLive = useRef<ReadonlySet<string>>(new Set());
  const key = keyOf(sessionIds);
  const liveKey = keyOf(live);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const get = (id: string) =>
      api.get(id, signal).then(
        (session) => {
          if (!signal.aborted) setRead((map) => new Map(map).set(id, session));
        },
        () => {
          // Read before: what it said stays, a refusal later is most often a restart.
          if (!signal.aborted) setRead((map) => (map.has(id) ? map : new Map(map).set(id, null)));
        },
      );
    const liveNow = new Set(idsOf(liveKey));
    for (const id of idsOf(key)) {
      const changed = liveNow.has(id) !== wasLive.current.has(id);
      if (!known.current.has(id) || (changed && known.current.get(id))) void get(id);
    }
    wasLive.current = liveNow;
    if (liveNow.size === 0) return () => controller.abort();
    const timer = setInterval(() => {
      if (document.visibilityState === 'hidden') return;
      for (const id of liveNow) if (known.current.get(id)) void get(id);
    }, READ_AGAIN_MS);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, [api, key, liveKey]);
  return read;
}
