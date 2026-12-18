'use client';

/**
 * Orchestrations in a workspace, read once and shared: the rail's badge, the sidebar panel's
 * list and the page's notice read the same overview and the same unseen failures
 * (`/api/workspaces/{id}/orchestrations`, what IAM gives the person there).
 *
 * The unseen failures (the badge) are polled on every page of the workspace; the overview only
 * while something shows it (`useOrchestrationsOverview`: the sidebar panel, the page).
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react';
import { authFetch } from '@/stores/auth';
import { useWorkspaceStore } from '@/stores/workspace';
import { useFeature } from '@/hooks/use-feature';
import { createJobsApi, workspaceJobsApi, type JobsApi } from '@/app/settings/system/orchestrations/jobs-api';
import { failuresSeenKey, useJobFailures } from '@/app/settings/system/orchestrations/failures';
import type { JobFailures, JobsOverview } from '@/app/settings/system/orchestrations/jobs-types';
import { usePoll } from '@/app/settings/system/use-poll';

const OVERVIEW_MS = 60_000;

export interface WorkspaceOrchestrations {
  workspaceId: string;
  api: JobsApi;
  overview: JobsOverview | null;
  failures: JobFailures | null;
  markSeen: () => void;
  /** Read the overview again now (after a start, or the page's own refresh). */
  reload: () => void;
  /** Say the overview is shown (polled meanwhile); returns the release. */
  watch: () => () => void;
}

const Context = createContext<WorkspaceOrchestrations | null>(null);

export function WorkspaceOrchestrationsProvider({
  workspaceId,
  enabled,
  children,
}: {
  workspaceId: string | null;
  /** The feature is on for the person: nothing is read otherwise. */
  enabled: boolean;
  children: ReactNode;
}) {
  const api = useMemo(
    () => createJobsApi(authFetch, workspaceJobsApi(workspaceId ?? '-')),
    [workspaceId],
  );
  const on = enabled && Boolean(workspaceId);
  const [overview, setOverview] = useState<JobsOverview | null>(null);
  const [reloads, setReloads] = useState(0);
  // How many shown things read the overview: none, no poll.
  const [watchers, setWatchers] = useState(0);
  const watch = useCallback(() => {
    setWatchers((n) => n + 1);
    return () => setWatchers((n) => n - 1);
  }, []);
  usePoll(
    (signal) =>
      api.overview(signal).then((result) => {
        if (!signal.aborted && result.ok) setOverview(result.data);
      }),
    OVERVIEW_MS,
    on && watchers > 0,
    [api, reloads],
  );
  const { failures, markSeen } = useJobFailures(api, on, failuresSeenKey(workspaceId));
  const value = useMemo<WorkspaceOrchestrations | null>(
    () =>
      on && workspaceId
        ? { workspaceId, api, overview, failures, markSeen, reload: () => setReloads((n) => n + 1), watch }
        : null,
    [on, workspaceId, api, overview, failures, markSeen, watch],
  );
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

/** The workspace's orchestrations, or null outside a workspace or with the feature off. */
export function useWorkspaceOrchestrations(): WorkspaceOrchestrations | null {
  return useContext(Context);
}

/** The workspace's orchestrations for something that shows the overview: it is polled while
 *  this is mounted (and not on the workspace's other pages). */
export function useOrchestrationsOverview(): WorkspaceOrchestrations | null {
  const shared = useContext(Context);
  const watch = shared?.watch;
  useEffect(() => watch?.(), [watch]);
  return shared;
}

/** "3" or "50+" unseen failed runs, or null when there are none. */
export function failuresBadge(failures: JobFailures | null): string | null {
  if (!failures || failures.count <= 0) return null;
  return failures.more ? `${failures.count}+` : String(failures.count);
}

/** The provider for the current workspace, with the feature on (the shell wraps its pages). */
export function CurrentWorkspaceOrchestrations({ children }: { children: ReactNode }) {
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const enabled = useFeature('orchestrations');
  return (
    <WorkspaceOrchestrationsProvider workspaceId={workspaceId} enabled={enabled}>
      {children}
    </WorkspaceOrchestrationsProvider>
  );
}
