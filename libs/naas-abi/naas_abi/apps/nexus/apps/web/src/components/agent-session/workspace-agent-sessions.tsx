'use client';

/**
 * The person's agent sessions in a workspace, read once and shared: the rail's badge, the
 * sidebar section's list and the session page read the same state.
 *
 * The count of the sessions that wait for the person (the badge) is read on every page of
 * the workspace, once a minute and only while the tab is visible. The list is read only
 * while something shows it (`useAgentSessionsList`: the sidebar section, the phone's list),
 * with the same pace; a page that sees a session change says so (`noteSession`), and both
 * are read again at once.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { authFetch } from '@/stores/auth';
import { useWorkspaceStore } from '@/stores/workspace';
import { useFeature } from '@/hooks/use-feature';
import { usePoll } from '@/app/settings/system/use-poll';
import { createAgentSessionsApi, type AgentSessionsApi } from '@/lib/agent-sessions/api';
import { appendPage, mergeFirstPage, upsertSession, waitingBadge } from '@/lib/agent-sessions/list-model';
import type { AgentProfile, AgentSession } from '@/lib/agent-sessions/types';

const POLL_MS = 60_000;
const PAGE_SIZE = 50;

export interface WorkspaceAgentSessions {
  workspaceId: string;
  api: AgentSessionsApi;
  /** "3" or "50+" sessions that wait for the person, or null. */
  waiting: string | null;
  sessions: AgentSession[] | null;
  /** More pages after the list. */
  hasMore: boolean;
  loadingMore: boolean;
  error: string | null;
  profiles: Record<string, AgentProfile>;
  loadMore: () => void;
  /** Read the count and the first page again now. */
  reload: () => void;
  /** A session the page read or started: its row changes now, then everything is read again. */
  noteSession: (session: AgentSession) => void;
  /** Say the list is shown (polled meanwhile); returns the release. */
  watch: () => () => void;
}

const Context = createContext<WorkspaceAgentSessions | null>(null);

export function WorkspaceAgentSessionsProvider({
  workspaceId,
  enabled,
  children,
}: {
  workspaceId: string | null;
  /** The feature is on for the person: nothing is read otherwise. */
  enabled: boolean;
  children: ReactNode;
}) {
  const api = useMemo(() => createAgentSessionsApi(authFetch), []);
  const on = enabled && Boolean(workspaceId);
  const [waiting, setWaiting] = useState<string | null>(null);
  const [sessions, setSessions] = useState<AgentSession[] | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<Record<string, AgentProfile>>({});
  const [reloads, setReloads] = useState(0);
  const [watchers, setWatchers] = useState(0);

  // Another workspace: nothing of the last one stays.
  useEffect(() => {
    setWaiting(null);
    setSessions(null);
    setCursor(null);
    setError(null);
    setProfiles({});
  }, [workspaceId]);

  const watch = useCallback(() => {
    setWatchers((n) => n + 1);
    return () => setWatchers((n) => n - 1);
  }, []);
  const reload = useCallback(() => setReloads((n) => n + 1), []);

  usePoll(
    (signal) =>
      api.list({ workspaceId: workspaceId!, state: 'waiting', limit: PAGE_SIZE, signal }).then(
        (page) => {
          if (!signal.aborted) setWaiting(waitingBadge(page.items.length, Boolean(page.cursor)));
        },
        () => undefined,
      ),
    POLL_MS,
    on,
    [api, workspaceId, reloads],
  );

  usePoll(
    (signal) =>
      api.list({ workspaceId: workspaceId!, limit: PAGE_SIZE, signal }).then(
        (page) => {
          if (signal.aborted) return;
          setError(null);
          setSessions((current) => {
            if (current === null) {
              setCursor(page.cursor);
              return page.items;
            }
            // Later pages already read stay; the cursor stays theirs.
            if (current.length <= page.items.length) setCursor(page.cursor);
            return mergeFirstPage(current, page.items);
          });
        },
        (err: unknown) => {
          if (!signal.aborted) setError(err instanceof Error ? err.message : 'The sessions could not be read');
        },
      ),
    POLL_MS,
    on && watchers > 0,
    [api, workspaceId, reloads],
  );

  // The profiles' names, for the rows of sessions with no title.
  useEffect(() => {
    if (!on || watchers === 0 || !workspaceId) return;
    const controller = new AbortController();
    api.profiles(workspaceId, controller.signal).then(
      (result) => {
        if (!controller.signal.aborted) setProfiles(Object.fromEntries(result.items.map((p) => [p.id, p])));
      },
      () => undefined,
    );
    return () => controller.abort();
  }, [api, on, watchers, workspaceId]);

  const loadMore = useCallback(() => {
    if (!workspaceId || !cursor || loadingMore) return;
    setLoadingMore(true);
    api
      .list({ workspaceId, cursor, limit: PAGE_SIZE })
      .then(
        (page) => {
          setSessions((current) => appendPage(current ?? [], page.items));
          setCursor(page.cursor);
        },
        (err: unknown) => setError(err instanceof Error ? err.message : 'The sessions could not be read'),
      )
      .finally(() => setLoadingMore(false));
  }, [api, cursor, loadingMore, workspaceId]);

  const noteSession = useCallback(
    (session: AgentSession) => {
      if (session.workspace_id !== workspaceId) return;
      setSessions((current) => (current === null ? current : upsertSession(current, session)));
      reload();
    },
    [reload, workspaceId],
  );

  const value = useMemo<WorkspaceAgentSessions | null>(
    () =>
      on && workspaceId
        ? {
            workspaceId,
            api,
            waiting,
            sessions,
            hasMore: Boolean(cursor),
            loadingMore,
            error,
            profiles,
            loadMore,
            reload,
            noteSession,
            watch,
          }
        : null,
    [on, workspaceId, api, waiting, sessions, cursor, loadingMore, error, profiles, loadMore, reload, noteSession, watch],
  );
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

/** The person's sessions in the workspace, or null outside a workspace or with the feature off. */
export function useWorkspaceAgentSessions(): WorkspaceAgentSessions | null {
  return useContext(Context);
}

/** The same, for something that shows the list: it is polled while this is mounted. */
export function useAgentSessionsList(): WorkspaceAgentSessions | null {
  const shared = useContext(Context);
  const watch = shared?.watch;
  useEffect(() => watch?.(), [watch]);
  return shared;
}

/** The provider for the current workspace, with the feature on (the shell wraps its pages). */
export function CurrentWorkspaceAgentSessions({ children }: { children: ReactNode }) {
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const enabled = useFeature('agent_session');
  return (
    <WorkspaceAgentSessionsProvider workspaceId={workspaceId} enabled={enabled}>
      {children}
    </WorkspaceAgentSessionsProvider>
  );
}
