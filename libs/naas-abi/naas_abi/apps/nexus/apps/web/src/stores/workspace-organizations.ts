'use client';

import { create } from 'zustand';
import { persist } from 'zustand/middleware';

/**
 * The organizations folded in the Workspaces list (sidebar), kept per browser: every
 * other one is open, new ones too. Keyed by ``organizationKey`` (lib/workspace-picker).
 */
interface WorkspaceOrganizationsState {
  collapsedOrganizations: string[];
  /** Folds an open organization, opens a folded one. */
  toggleOrganization: (key: string) => void;
}

export const useWorkspaceOrganizationsStore = create<WorkspaceOrganizationsState>()(
  persist(
    (set, get) => ({
      collapsedOrganizations: [],
      toggleOrganization: (key) =>
        set({
          collapsedOrganizations: get().collapsedOrganizations.includes(key)
            ? get().collapsedOrganizations.filter((item) => item !== key)
            : [...get().collapsedOrganizations, key],
        }),
    }),
    {
      name: 'nexus-workspace-organizations',
      partialize: (state) => ({ collapsedOrganizations: state.collapsedOrganizations }),
      // A stored value that is not a list of keys (edited by hand, an older shape) folds none.
      merge: (persisted, current) => {
        const stored = (persisted as Partial<WorkspaceOrganizationsState> | undefined)?.collapsedOrganizations;
        return {
          ...current,
          collapsedOrganizations: Array.isArray(stored)
            ? stored.filter((key): key is string => typeof key === 'string')
            : [],
        };
      },
    },
  ),
);
