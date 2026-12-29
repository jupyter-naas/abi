'use client';

/**
 * One session, followed live: `GET /{id}` (tried again after a 5xx or a network error, as the
 * stream is), then the stream from `seq` 0 (the stored events,
 * then the live ones) into the view model. A `status` event reads the session again, so its
 * state, its title and its open requests stay right in the header and in the sidebar; so does
 * an `agent_settings` event, for the model and the effort in the sidebar.
 *
 * With an `events` source (a work run's events), the session is not read (a person who does
 * not own it may not read it): only its events are followed, from the source's path, and its
 * state is the one its events give.
 */
import { useCallback, useEffect, useReducer, useRef, useState } from 'react';
import { msg, translate } from '@/i18n/message';
import { AgentSessionApiError, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { emptyView, reduceSession } from '@/lib/agent-sessions/reducer';
import { followSession, readWithRetry, type FollowState } from '@/lib/agent-sessions/stream';
import type { AgentSession } from '@/lib/agent-sessions/types';

/** Another stream of a session's events, read only: a work run's (`GET .../runs/{run}/events`). */
export interface SessionEventSource {
  /** The stream's path, under the API's host. */
  path: string;
  /** The header's title and line, in place of the session's own. */
  title: string;
  subtitle?: string;
}

const STATUS_READ_DELAY_MS = 250;

export function useAgentSession(
  sessionId: string,
  api: AgentSessionsApi,
  onSessionChange?: (session: AgentSession) => void,
  source?: SessionEventSource,
) {
  const [session, setSession] = useState<AgentSession | null>(null);
  const [error, setError] = useState<AgentSessionApiError | null>(null);
  const [view, dispatch] = useReducer(reduceSession, null, () => emptyView());
  const [follow, setFollow] = useState<FollowState>('connecting');
  const changed = useRef(onSessionChange);
  changed.current = onSessionChange;
  const readTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const sourcePath = source?.path ?? null;

  const refresh = useCallback(async () => {
    if (sourcePath !== null) return null;
    try {
      const next = await api.get(sessionId);
      setSession(next);
      changed.current?.(next);
      return next;
    } catch (err) {
      if (err instanceof AgentSessionApiError && (err.kind === 'not_found' || err.kind === 'forbidden')) setError(err);
      return null;
    }
  }, [api, sessionId, sourcePath]);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    (async () => {
      try {
        if (sourcePath !== null) {
          await followSession({ sessionId, path: sourcePath, afterSeq: 0, signal, onState: setFollow, onEvent: dispatch });
          return;
        }
        // The API may restart while the page opens ("Needs you" links): try the read again.
        const first = await readWithRetry((s) => api.get(sessionId, s), {
          signal,
          onRetry: () => setFollow('reconnecting'),
        });
        if (!first || signal.aborted) return;
        setSession(first);
        changed.current?.(first);
        await followSession({
          sessionId,
          afterSeq: 0,
          signal,
          onState: setFollow,
          onEvent: (event) => {
            dispatch(event);
            if (event.kind === 'status' || event.kind === 'agent_settings') {
              if (readTimer.current) clearTimeout(readTimer.current);
              readTimer.current = setTimeout(() => void refresh(), STATUS_READ_DELAY_MS);
            }
          },
        });
      } catch (err) {
        if (signal.aborted) return;
        setError(err instanceof AgentSessionApiError ? err : new AgentSessionApiError('other', 0, translate(msg('agentSessions.readFailed'))));
      }
    })();
    return () => {
      controller.abort();
      if (readTimer.current) clearTimeout(readTimer.current);
    };
  }, [api, refresh, sessionId, sourcePath]);

  return { session, view, error, follow, refresh };
}
