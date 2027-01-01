'use client';

/**
 * The workspace's Work state, read once and shared by the sidebar section and the Work pages:
 * its projects and workflows (with what the caller may do on them), and one stream of its
 * board's changes.
 *
 * Nothing is read while nothing shows Work: a page or the section calls `useWorkspaceWork`,
 * which watches while it is mounted. Then the projects and the workflows are read, and the
 * changes are followed (one connection for the workspace, whatever the number of pages).
 * After each connect and each `reset` the stream has lost changes: the projects and the
 * workflows are read again, and each listener (`subscribe`, the board's) gets a `sync`, to
 * read the board again.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { authFetch } from '@/stores/auth';
import { useWorkspaceStore } from '@/stores/workspace';
import { useFeature } from '@/hooks/use-feature';
import { createWorkApi, errorMessage, type WorkApi } from '@/lib/work/api';
import { followChanges, readsOf, type ChangesState, type SyncReason } from '@/lib/work/changes';
import type { BoardChange, Project, Workflow } from '@/lib/work/types';

export type WorkEvent = { type: 'sync'; reason: SyncReason } | { type: 'change'; change: BoardChange };

export interface WorkspaceWork {
  workspaceId: string;
  api: WorkApi;
  /** The workspace's projects the caller may list, by name; null until read. */
  projects: Project[] | null;
  /** The caller may make a project (`CreateProject`). */
  canCreateProject: boolean;
  /** The workspace's workflows; null until read. */
  workflows: Workflow[] | null;
  canCreateWorkflow: boolean;
  /** The last projects read's failure, in words; null after a good one. */
  projectsError: string | null;
  /** The last workflows read's failure, in words; null after a good one. */
  workflowsError: string | null;
  /** The live stream's state. */
  live: ChangesState | 'off';
  /** Read the projects (and the workflows) again now. */
  reload: () => void;
  /** A project a page wrote: it shows at once, then the list is read again. */
  noteProject: (project: Project) => void;
  /** A project a page deleted, or found gone: it goes at once, then the list is read again. */
  forgetProject: (projectId: number) => void;
  /** Each change and each `sync` of the stream. Returns the unsubscribe. */
  subscribe: (listener: (event: WorkEvent) => void) => () => void;
  /** Say Work is shown (read and followed meanwhile); returns the release. */
  watch: () => () => void;
}

const Context = createContext<WorkspaceWork | null>(null);

export function byName(a: { name: string }, b: { name: string }): number {
  return a.name.localeCompare(b.name, undefined, { sensitivity: 'base' });
}

/** `project` in `list` (replaced by id, or added), in name order. */
export function upsertProject(list: readonly Project[], project: Project): Project[] {
  const rest = list.filter((p) => p.id !== project.id);
  return [...rest, project].sort(byName);
}

export function WorkspaceWorkProvider({
  workspaceId,
  enabled,
  api: givenApi,
  children,
}: {
  workspaceId: string | null;
  /** The feature is on for the person: nothing is read otherwise. */
  enabled: boolean;
  /** For tests: the API to use. */
  api?: WorkApi;
  children: ReactNode;
}) {
  const defaultApi = useMemo(() => createWorkApi(authFetch), []);
  const api = givenApi ?? defaultApi;
  const [watchers, setWatchers] = useState(0);
  const on = enabled && Boolean(workspaceId) && watchers > 0;
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [canCreateProject, setCanCreateProject] = useState(false);
  const [workflows, setWorkflows] = useState<Workflow[] | null>(null);
  const [canCreateWorkflow, setCanCreateWorkflow] = useState(false);
  const [projectsError, setProjectsError] = useState<string | null>(null);
  const [workflowsError, setWorkflowsError] = useState<string | null>(null);
  const [live, setLive] = useState<ChangesState | 'off'>('off');
  const [reads, setReads] = useState({ projects: 0, workflows: 0 });
  const listeners = useRef(new Set<(event: WorkEvent) => void>());

  // Another workspace: nothing of the last one stays.
  useEffect(() => {
    setProjects(null);
    setWorkflows(null);
    setCanCreateProject(false);
    setCanCreateWorkflow(false);
    setProjectsError(null);
    setWorkflowsError(null);
  }, [workspaceId]);

  const watch = useCallback(() => {
    setWatchers((n) => n + 1);
    return () => setWatchers((n) => n - 1);
  }, []);
  const readProjects = useCallback(() => setReads((r) => ({ ...r, projects: r.projects + 1 })), []);
  const readWorkflows = useCallback(() => setReads((r) => ({ ...r, workflows: r.workflows + 1 })), []);
  const reload = useCallback(() => setReads((r) => ({ projects: r.projects + 1, workflows: r.workflows + 1 })), []);

  useEffect(() => {
    if (!on || !workspaceId) return;
    const controller = new AbortController();
    api.projects(workspaceId, controller.signal).then(
      (list) => {
        if (controller.signal.aborted) return;
        setProjects([...list.items].sort(byName));
        setCanCreateProject(list.allowed.includes('CreateProject'));
        setProjectsError(null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setProjectsError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, on, workspaceId, reads.projects]);

  useEffect(() => {
    if (!on || !workspaceId) return;
    const controller = new AbortController();
    api.workflows(workspaceId, controller.signal).then(
      (list) => {
        if (controller.signal.aborted) return;
        setWorkflows([...list.items].sort(byName));
        setCanCreateWorkflow(list.allowed.includes('CreateWorkflow'));
        setWorkflowsError(null);
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setWorkflowsError(errorMessage(err));
      },
    );
    return () => controller.abort();
  }, [api, on, workspaceId, reads.workflows]);

  // One stream of the board's changes while Work is shown.
  useEffect(() => {
    if (!on || !workspaceId) {
      setLive('off');
      return;
    }
    const controller = new AbortController();
    const emit = (event: WorkEvent) => listeners.current.forEach((listener) => listener(event));
    followChanges({
      workspaceId,
      signal: controller.signal,
      onState: setLive,
      onSync: (reason) => {
        // The first connect too: a change made between the first read and the connect is
        // not sent.
        reload();
        emit({ type: 'sync', reason });
      },
      onChange: (change) => {
        const what = readsOf(change);
        if (what.projects) readProjects();
        if (what.workflows) readWorkflows();
        emit({ type: 'change', change });
      },
    }).catch(() => {
      // A 404 or a 403: the feature went off for the caller. The pages' reads say so.
      if (!controller.signal.aborted) setLive('ended');
    });
    return () => controller.abort();
  }, [api, on, workspaceId, reload, readProjects, readWorkflows]);

  const subscribe = useCallback((listener: (event: WorkEvent) => void) => {
    listeners.current.add(listener);
    return () => {
      listeners.current.delete(listener);
    };
  }, []);

  const noteProject = useCallback(
    (project: Project) => {
      if (project.workspace_id !== workspaceId) return;
      setProjects((current) => upsertProject(current ?? [], project));
      readProjects();
    },
    [readProjects, workspaceId],
  );

  const forgetProject = useCallback(
    (projectId: number) => {
      setProjects((current) => current?.filter((project) => project.id !== projectId) ?? null);
      readProjects();
    },
    [readProjects],
  );

  const value = useMemo<WorkspaceWork | null>(
    () =>
      enabled && workspaceId
        ? {
            workspaceId,
            api,
            projects,
            canCreateProject,
            workflows,
            canCreateWorkflow,
            projectsError,
            workflowsError,
            live,
            reload,
            noteProject,
            forgetProject,
            subscribe,
            watch,
          }
        : null,
    [
      enabled,
      workspaceId,
      api,
      projects,
      canCreateProject,
      workflows,
      canCreateWorkflow,
      projectsError,
      workflowsError,
      live,
      reload,
      noteProject,
      forgetProject,
      subscribe,
      watch,
    ],
  );
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

/**
 * The workspace's Work state, watched while the caller is mounted (read, and its changes
 * followed); null outside a workspace or with the feature off.
 */
export function useWorkspaceWork(): WorkspaceWork | null {
  const shared = useContext(Context);
  const watch = shared?.watch;
  useEffect(() => watch?.(), [watch]);
  return shared;
}

/** Each change and `sync` of the workspace's stream, while mounted. */
export function useWorkEvents(listener: (event: WorkEvent) => void): void {
  const shared = useContext(Context);
  const latest = useRef(listener);
  latest.current = listener;
  const subscribe = shared?.subscribe;
  useEffect(() => subscribe?.((event) => latest.current(event)), [subscribe]);
}

/** The provider for the current workspace, with the feature on (the shell wraps its pages). */
export function CurrentWorkspaceWork({ children }: { children: ReactNode }) {
  const workspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const enabled = useFeature('work');
  return (
    <WorkspaceWorkProvider workspaceId={workspaceId} enabled={enabled}>
      {children}
    </WorkspaceWorkProvider>
  );
}
