import { useEffect, useMemo } from 'react';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { failureText, msg, UserError, type Text } from '@/i18n/message';
import { filterCodeRepos, peekCodeRepos, readCodeRepos, type CodeRepo } from '@/lib/code-repos';
import { onResourceSessionChange, ResourceSessionChanged, useResourceCache } from '@/lib/resource-cache';
import { authFetch } from '@/stores/auth';

/** Shared selection for the Code sub-app: which repository the Workspaces /
 * Branches / Pull-requests views operate on. Persisted so it survives reloads
 * and is shared between the section panel (selector) and the pages. */
interface CodeState {
  selectedRepoId: string;
  /** The workspace whose default repository was asked for (found or not): with no
   *  selection after it, that workspace has no repository to open. Not persisted. */
  defaultRepoCheckedFor: string;
  /** Active git ref when browsing a repo (real Forgejo branch, not navbar fake). */
  activeBranch: string | null;
  /** Bound Coder workspace name when one is selected / running for the repo. */
  coderWorkspace: string | null;
  coderPhase: string | null;
  /** Coder dashboard URL for the focused workspace (new tab). */
  coderUiUrl: string | null;
  /** Local sandbox runtime (Slides-parity). */
  sandboxRuntimeStatus: 'idle' | 'ensuring' | 'ready' | 'degraded' | 'error';
  refreshToken: number;
  setSelectedRepoId: (repoId: string) => void;
  setRuntimeMeta: (meta: {
    activeBranch?: string | null;
    coderWorkspace?: string | null;
    coderPhase?: string | null;
    coderUiUrl?: string | null;
    sandboxRuntimeStatus?: CodeState['sandboxRuntimeStatus'];
  }) => void;
  bumpRefreshToken: () => void;
  clearRuntimeMeta: () => void;
}

export const CODE_FILE_UPDATED_EVENT = 'code-file-updated';

export type CodeFileUpdatedDetail = {
  repoId?: string;
  path?: string;
  source?: string;
};

export function dispatchCodeFileUpdated(detail: CodeFileUpdatedDetail = {}) {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(
    new CustomEvent<CodeFileUpdatedDetail>(CODE_FILE_UPDATED_EVENT, { detail }),
  );
}

export const useCodeStore = create<CodeState>()(
  persist(
    (set, get) => ({
      selectedRepoId: '',
      defaultRepoCheckedFor: '',
      activeBranch: null,
      coderWorkspace: null,
      coderPhase: null,
      coderUiUrl: null,
      sandboxRuntimeStatus: 'idle',
      refreshToken: 0,
      // Another repository: the branch that was open is not one of its own.
      setSelectedRepoId: (repoId) =>
        set((state) => (state.selectedRepoId === repoId ? {} : { selectedRepoId: repoId, activeBranch: null })),
      setRuntimeMeta: (meta) =>
        set({
          activeBranch:
            meta.activeBranch !== undefined ? meta.activeBranch : get().activeBranch,
          coderWorkspace:
            meta.coderWorkspace !== undefined
              ? meta.coderWorkspace
              : get().coderWorkspace,
          coderPhase:
            meta.coderPhase !== undefined ? meta.coderPhase : get().coderPhase,
          coderUiUrl:
            meta.coderUiUrl !== undefined ? meta.coderUiUrl : get().coderUiUrl,
          sandboxRuntimeStatus:
            meta.sandboxRuntimeStatus !== undefined
              ? meta.sandboxRuntimeStatus
              : get().sandboxRuntimeStatus,
        }),
      bumpRefreshToken: () =>
        set((state) => ({ refreshToken: state.refreshToken + 1 })),
      clearRuntimeMeta: () =>
        set({
          activeBranch: null,
          coderWorkspace: null,
          coderPhase: null,
          coderUiUrl: null,
          sandboxRuntimeStatus: 'idle',
        }),
    }),
    {
      name: 'nexus:code:selected-repo',
      partialize: (s) => ({ selectedRepoId: s.selectedRepoId }),
    },
  ),
);

/**
 * A workspace's repositories, read once for the sidebar and the repositories page, with the
 * sidebar's search, which narrows both. Apart from `useCodeStore`, which writes to the browser's
 * storage on every change.
 */
interface CodeReposState {
  /** Null until a list of the workspace is read. */
  repos: CodeRepo[] | null;
  /** The workspace the repositories, their error and the search belong to. */
  workspaceId: string;
  /** Why the last read failed; the list shown before it stays. */
  error: Text | null;
  searchQuery: string;
  /** Shows the repositories held at once; reads them again when old. */
  fetchRepos: (workspaceId: string) => Promise<void>;
  setSearchQuery: (query: string) => void;
}

const NO_REPOS = { repos: null, workspaceId: '', error: null, searchQuery: '' };

export const useCodeReposStore = create<CodeReposState>()((set, get) => ({
  ...NO_REPOS,
  fetchRepos: async (workspaceId) => {
    if (!workspaceId) return;
    // Another workspace: its own repositories, no search carried over.
    if (get().workspaceId !== workspaceId) set({ ...NO_REPOS, workspaceId });
    const held = peekCodeRepos(workspaceId);
    if (held) set({ repos: held.data, error: null });
    if (held?.fresh) return;
    try {
      const res = await readCodeRepos(workspaceId);
      if (!res.ok) throw new UserError(msg('shell.sidebar.code.loadFailed', { status: res.status }));
      const repos = (await res.json()) as CodeRepo[];
      if (get().workspaceId === workspaceId) set({ repos, error: null });
    } catch (error) {
      if (get().workspaceId !== workspaceId) return;
      // The access changed during the read: its answer was dropped, ask again.
      if (error instanceof ResourceSessionChanged) return get().fetchRepos(workspaceId);
      set({ error: failureText(error, msg('common.somethingWentWrong')) });
    }
  },
  setSearchQuery: (query) => set({ searchQuery: query }),
}));

// Another identity: nothing of the previous one is shown.
onResourceSessionChange(() => useCodeReposStore.setState(NO_REPOS));

const NONE: CodeRepo[] = [];

/** The workspace's repositories, and those the search keeps. Another workspace's are never returned. */
export function useCodeRepos(workspaceId: string) {
  const list = useCodeReposStore((s) => (s.workspaceId === workspaceId ? s.repos : null));
  const error = useCodeReposStore((s) => (s.workspaceId === workspaceId ? s.error : null));
  const query = useCodeReposStore((s) => s.searchQuery);
  const fetchRepos = useCodeReposStore((s) => s.fetchRepos);
  useEffect(() => {
    void fetchRepos(workspaceId);
    // Someone else signed in from another tab: the list was emptied above, read theirs.
    return onResourceSessionChange(() => {
      if (useResourceCache.getState().session !== null) void fetchRepos(workspaceId);
    });
  }, [workspaceId, fetchRepos]);
  const repos = list ?? NONE;
  const shown = useMemo(() => filterCodeRepos(repos, query), [repos, query]);
  return { repos, shown, loaded: list !== null, loading: list === null && !error, error };
}

/** Ensure a repository is selected (defaulting to the first available) even
 * when the section panel (selector) is not mounted. Returns the current selection. */
export function useEnsureSelectedRepo(workspaceId: string): string {
  const { selectedRepoId, setSelectedRepoId } = useCodeStore();
  useEffect(() => {
    if (!workspaceId || selectedRepoId) return;
    void (async () => {
      try {
        // Seed from the team-shared default repo for this Nexus workspace.
        const res = await authFetch(
          `/api/coding-environments/default-repo?workspace_id=${encodeURIComponent(workspaceId)}`,
        );
        if (!res.ok) return;
        const data = (await res.json()) as { repo_id?: string };
        if (data?.repo_id) setSelectedRepoId(data.repo_id);
      } catch {
        // ignore: pages fall back to the server default repo
      } finally {
        useCodeStore.setState({ defaultRepoCheckedFor: workspaceId });
      }
    })();
  }, [workspaceId, selectedRepoId, setSelectedRepoId]);
  return selectedRepoId;
}
