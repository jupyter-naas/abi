'use client';

import { create } from 'zustand';
import { msg, type Text } from '@/i18n/message';

/**
 * Shell-owned status footer: page-level Refresh handler + optional coding
 * overrides. User and Business Workspace come from auth/workspace stores.
 * Slides and Code fill repo / branch when relevant.
 */
interface PlatformStatusState {
  onRefresh: (() => void) | null;
  /** The Refresh button's tip: the page's own, else "Refresh" in the page's language. */
  refreshTitle: Text;
  refreshing: boolean;
  /** Forgejo/git repo id when a page knows a better value than route defaults. */
  repoOverride: string | null;
  branchOverride: string | null;
  dirtyOverride: boolean | null;
  setRefresh: (opts: { onRefresh: (() => void) | null; title?: Text }) => void;
  setRefreshing: (refreshing: boolean) => void;
  clearRefresh: () => void;
  setCodingOverrides: (meta: {
    repo?: string | null;
    branch?: string | null;
    dirty?: boolean | null;
  }) => void;
  clearCodingOverrides: () => void;
}

const DEFAULT_REFRESH_TITLE = msg('common.refresh');

export const usePlatformStatusStore = create<PlatformStatusState>((set) => ({
  onRefresh: null,
  refreshTitle: DEFAULT_REFRESH_TITLE,
  refreshing: false,
  repoOverride: null,
  branchOverride: null,
  dirtyOverride: null,
  setRefresh: ({ onRefresh, title }) =>
    set({
      onRefresh,
      refreshTitle: title ?? DEFAULT_REFRESH_TITLE,
    }),
  setRefreshing: (refreshing) => set({ refreshing }),
  clearRefresh: () =>
    set({
      onRefresh: null,
      refreshTitle: DEFAULT_REFRESH_TITLE,
      refreshing: false,
    }),
  setCodingOverrides: (meta) =>
    set((state) => ({
      repoOverride: meta.repo !== undefined ? meta.repo : state.repoOverride,
      branchOverride: meta.branch !== undefined ? meta.branch : state.branchOverride,
      dirtyOverride: meta.dirty !== undefined ? meta.dirty : state.dirtyOverride,
    })),
  clearCodingOverrides: () =>
    set({
      repoOverride: null,
      branchOverride: null,
      dirtyOverride: null,
    }),
}));
