import { useEffect } from 'react';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { failureText, msg, UserError, type Text } from '@/i18n/message';
import { peekCodeRepos, readCodeRepos, type CodeRepo } from '@/lib/code-repos';
import { onResourceSessionChange } from '@/lib/resource-cache';
import { authFetch } from '@/stores/auth';

/** What the Code sub-app shares between the section panel and the pages: the
 * workspace's repositories with the sidebar's search, and the repository the
 * Workspaces / Branches / Pull-requests views operate on. Only that selection
 * is persisted, so it survives reloads. */
interface CodeState {
  /** The repositories of `reposFor` (read them with `useCodeRepos`). */
  repos: CodeRepo[];
  /** The workspace the repositories, their error and the search belong to. */
  reposFor: string;
  /** A list of the workspace was read (empty or not). */
  reposLoaded: boolean;
  /** Why the last read failed; the list shown before it stays. */
  reposError: Text | null;
  /** The sidebar's search: it narrows the sidebar and the repositories page alike. */
  searchQuery: string;
  /** Shows the repositories held at once; reads them again when old. */
  fetchRepos: (workspaceId: string) => Promise<void>;
  setSearchQuery: (query: string) => void;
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

const NO_REPOS = {
  repos: [] as CodeRepo[],
  reposFor: '',
  reposLoaded: false,
  reposError: null as Text | null,
  searchQuery: '',
};

export const useCodeStore = create<CodeState>()(
  persist(
    (set, get) => ({
      ...NO_REPOS,
      fetchRepos: async (workspaceId) => {
        if (!workspaceId) return;
        // Another workspace: its own repositories, no search carried over.
        if (get().reposFor !== workspaceId) set({ ...NO_REPOS, reposFor: workspaceId });
        const held = peekCodeRepos<CodeRepo>(workspaceId);
        if (held) set({ repos: held.data, reposLoaded: true, reposError: null });
        if (held?.fresh) return;
        try {
          // Callers at the same time (the page and the sidebar) share one request.
          const res = await readCodeRepos(workspaceId);
          if (!res.ok) throw new UserError(msg('shell.sidebar.code.loadFailed', { status: res.status }));
          const repos = (await res.json()) as CodeRepo[];
          if (get().reposFor === workspaceId) set({ repos, reposLoaded: true, reposError: null });
        } catch (error) {
          if (get().reposFor === workspaceId)
            set({ reposError: failureText(error, msg('common.somethingWentWrong')) });
        }
      },
      setSearchQuery: (query) => set({ searchQuery: query }),
      selectedRepoId: '',
      defaultRepoCheckedFor: '',
      activeBranch: null,
      coderWorkspace: null,
      coderPhase: null,
      coderUiUrl: null,
      sandboxRuntimeStatus: 'idle',
      refreshToken: 0,
      setSelectedRepoId: (repoId) => set({ selectedRepoId: repoId }),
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

// Another identity: nothing of the previous one is shown.
onResourceSessionChange(() => useCodeStore.setState(NO_REPOS));

/**
 * The workspace's repositories, one list for the sidebar and the repositories page. Read on
 * mount and whenever `visit` changes (the sidebar stays mounted while pages create repositories):
 * a fresh list asks nothing. Another workspace's are never returned.
 */
export function useCodeRepos(workspaceId: string, visit?: string) {
  const mine = useCodeStore((s) => s.reposFor === workspaceId);
  const repos = useCodeStore((s) => s.repos);
  const loaded = useCodeStore((s) => s.reposLoaded);
  const error = useCodeStore((s) => s.reposError);
  const fetchRepos = useCodeStore((s) => s.fetchRepos);
  useEffect(() => {
    void fetchRepos(workspaceId);
  }, [workspaceId, visit, fetchRepos]);
  return {
    repos: mine ? repos : NO_REPOS.repos,
    /** Nothing to show yet: neither a list nor a failure. */
    loading: !mine || (!loaded && !error),
    loaded: mine && loaded,
    error: mine ? error : null,
  };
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
