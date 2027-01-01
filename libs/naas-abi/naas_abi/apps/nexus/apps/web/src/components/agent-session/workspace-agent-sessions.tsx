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
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { msg, translate } from '@/i18n/message';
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
  /**
   * The person's id as the sessions name their owner; null until one of their sessions is read.
   * The list of the API holds only the person's own sessions, so any of them says it.
   */
  me: string | null;
  /** More pages after the list. */
  hasMore: boolean;
  /**
   * The cursor of the next page while the list may load it with no click (on scroll); null
   * after a failed read of that page, until its cursor changes or the person asks again.
   */
  autoLoadKey: string | null;
  loadingMore: boolean;
  error: string | null;
  profiles: Record<string, AgentProfile>;
  /** Read the next page (one read at a time; the same function on each render). */
  loadMore: () => void;
  /** Read the count and the first page again now. */
  reload: () => void;
  /**
   * A session the page read or started: its row changes now, then everything is read again. The
   * session of another person (an administrator may open it) does not come in the person's list.
   */
  noteSession: (session: AgentSession) => void;
  /** Say the list is shown (polled meanwhile); returns the release. */
  watch: () => () => void;
}

const Context = createContext<WorkspaceAgentSessions | null>(null);

export function WorkspaceAgentSessionsProvider({
  workspaceId,
  enabled,
  api: givenApi,
  children,
}: {
  workspaceId: string | null;
  /** The feature is on for the person: nothing is read otherwise. */
  enabled: boolean;
  /** For tests: the API to use. */
  api?: AgentSessionsApi;
  children: ReactNode;
}) {
  const defaultApi = useMemo(() => createAgentSessionsApi(authFetch), []);
  const api = givenApi ?? defaultApi;
  const on = enabled && Boolean(workspaceId);
  const [waiting, setWaiting] = useState<string | null>(null);
  const [sessions, setSessions] = useState<AgentSession[] | null>(null);
  const [me, setMe] = useState<string | null>(null);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [profiles, setProfiles] = useState<Record<string, AgentProfile>>({});
  const [reloads, setReloads] = useState(0);
  const [watchers, setWatchers] = useState(0);
  /** The cursor whose page failed to load: no read of it with no click. */
  const [failedCursor, setFailedCursor] = useState<string | null>(null);
  const cursorRef = useRef<string | null>(null);
  const meRef = useRef<string | null>(null);
  const moreRead = useRef<AbortController | null>(null);

  useEffect(() => {
    cursorRef.current = cursor;
  }, [cursor]);

  useEffect(() => {
    meRef.current = me;
  }, [me]);

  // Another workspace: nothing of the last one stays, and a page read for it stops.
  useEffect(() => {
    moreRead.current?.abort();
    moreRead.current = null;
    cursorRef.current = null;
    setWaiting(null);
    setSessions(null);
    setMe(null);
    setCursor(null);
    setLoadingMore(false);
    setFailedCursor(null);
    setError(null);
    setProfiles({});
  }, [workspaceId]);

  useEffect(() => () => moreRead.current?.abort(), []);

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
          if (page.items[0]) setMe(page.items[0].owner);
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
          if (!signal.aborted) setError(err instanceof Error ? err.message : translate(msg('agentSessions.listFailed')));
        },
      ),
    POLL_MS,
    on && watchers > 0,
    [api, workspaceId, reloads],
  );

  // The profiles' names, for the rows and the page of sessions with no title: read once.
  useEffect(() => {
    if (!on || !workspaceId) return;
    const controller = new AbortController();
    api.profiles(workspaceId, controller.signal).then(
      (result) => {
        if (!controller.signal.aborted) setProfiles(Object.fromEntries(result.items.map((p) => [p.id, p])));
      },
      () => undefined,
    );
    return () => controller.abort();
  }, [api, on, workspaceId]);

  const loadMore = useCallback(() => {
    const from = cursorRef.current;
    if (!workspaceId || !from || moreRead.current) return;
    const controller = new AbortController();
    moreRead.current = controller;
    setLoadingMore(true);
    api.list({ workspaceId, cursor: from, limit: PAGE_SIZE, signal: controller.signal }).then(
      (page) => {
        if (controller.signal.aborted) return;
        moreRead.current = null;
        setLoadingMore(false);
        setError(null);
        setFailedCursor(null);
        setSessions((current) => appendPage(current ?? [], page.items));
        cursorRef.current = page.cursor;
        setCursor(page.cursor);
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        moreRead.current = null;
        setLoadingMore(false);
        setFailedCursor(from);
        setError(err instanceof Error ? err.message : translate(msg('agentSessions.listFailed')));
      },
    );
  }, [api, workspaceId]);

  const noteSession = useCallback(
    (session: AgentSession) => {
      if (session.workspace_id !== workspaceId) return;
      if (session.owner === meRef.current) setSessions((current) => (current === null ? current : upsertSession(current, session)));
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
            me,
            hasMore: Boolean(cursor),
            autoLoadKey: cursor && cursor !== failedCursor ? cursor : null,
            loadingMore,
            error,
            profiles,
            loadMore,
            reload,
            noteSession,
            watch,
          }
        : null,
    [on, workspaceId, api, waiting, sessions, me, cursor, failedCursor, loadingMore, error, profiles, loadMore, reload, noteSession, watch],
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
