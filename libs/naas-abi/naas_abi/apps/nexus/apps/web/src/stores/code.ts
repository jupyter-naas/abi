import { useEffect } from 'react';
import { create } from 'zustand';
import { persist } from 'zustand/middleware';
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
