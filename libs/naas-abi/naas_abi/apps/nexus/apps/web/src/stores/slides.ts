'use client';

import { create } from 'zustand';
import { persist } from 'zustand/middleware';
import { invalidateOfficeProjects } from '@/lib/office-lists';

export interface SlidesProject {
  slug: string;
  title: string;
  branch: string;
  deck_path: string;
  template_id: string;
  updated_at?: string | null;
  commit_sha?: string | null;
  archived?: boolean;
}

export type SlidesEditorMode = 'preview' | 'code';

export type SlidesSidebarView = 'decks' | 'filmstrip';

export type SlidesFilmstripDeck = {
  workspaceId: string;
  slug: string;
  html: string;
  disabled: boolean;
  /** Slides a refused save flags (their ids): the filmstrip marks them (#2207). */
  failing?: string[];
};

/** Where the open deck lives: the workspace's Code repository and the deck's branch. */
export type SlidesDeckRepo = { repoId: string | null; branch: string | null };

/** Dispatched when Abi (or another client) writes the open deck. */
export const SLIDES_DECK_UPDATED_EVENT = 'slides-deck-updated';

export type SlidesDeckUpdatedDetail = {
  slug?: string;
  source?: string;
  title?: string;
};

interface SlidesState {
  selectedSlug: string | null;
  selectedTitle: string | null;
  sidebarView: SlidesSidebarView;
  selectedIndex: number;
  /** Number of slides in the open deck (0 when none is open). Sent to Abi with selectedIndex. */
  slideCount: number;
  filmstrip: SlidesFilmstripDeck | null;
  reorderOpenDeck: ((fromIndex: number, toIndex: number) => void) | null;
  editorMode: SlidesEditorMode;
  /** The open deck's repository and branch, as the API names them (the status footer). */
  deckRepo: SlidesDeckRepo | null;
  /** Local editor buffer differs from last Save. */
  deckDirty: boolean;
  /** Monotonic token; editor listens and reloads deck from server. */
  refreshToken: number;
  /** True while Abi is running a slides write/replace tool. */
  agentWriting: boolean;
  setSelectedSlug: (slug: string | null) => void;
  setSelectedTitle: (title: string | null) => void;
  setSidebarView: (view: SlidesSidebarView) => void;
  setSelectedIndex: (index: number) => void;
  setSlideCount: (count: number) => void;
  setFilmstrip: (filmstrip: SlidesFilmstripDeck | null) => void;
  setReorderOpenDeck: (fn: ((fromIndex: number, toIndex: number) => void) | null) => void;
  setEditorMode: (mode: SlidesEditorMode) => void;
  setDeckRepo: (repo: SlidesDeckRepo | null) => void;
  setDeckDirty: (dirty: boolean) => void;
  requestDeckRefresh: (slug?: string | null) => void;
  setAgentWriting: (writing: boolean) => void;
}

export const useSlidesStore = create<SlidesState>()(
  persist(
    (set, get) => ({
      selectedSlug: null,
      selectedTitle: null,
      sidebarView: 'decks',
      selectedIndex: 0,
      slideCount: 0,
      filmstrip: null,
      reorderOpenDeck: null,
      editorMode: 'preview',
      deckRepo: null,
      deckDirty: false,
      refreshToken: 0,
      agentWriting: false,
      setSelectedSlug: (slug) => set({ selectedSlug: slug }),
      setSelectedTitle: (title) => set({ selectedTitle: title }),
      setSidebarView: (view) => set({ sidebarView: view }),
      setSelectedIndex: (index) => set({ selectedIndex: index }),
      setSlideCount: (count) => set({ slideCount: count }),
      setFilmstrip: (filmstrip) => set({ filmstrip }),
      setReorderOpenDeck: (fn) => set({ reorderOpenDeck: fn }),
      setEditorMode: (mode) => set({ editorMode: mode }),
      setDeckRepo: (repo) => set({ deckRepo: repo }),
      setDeckDirty: (dirty) => set({ deckDirty: dirty }),
      requestDeckRefresh: (slug) => {
        const open = get().selectedSlug;
        if (slug && open && slug !== open) return;
        set({ refreshToken: get().refreshToken + 1 });
      },
      setAgentWriting: (writing) => set({ agentWriting: writing }),
    }),
    {
      name: 'nexus:slides:selected',
      partialize: (s) => ({
        selectedSlug: s.selectedSlug,
        selectedTitle: s.selectedTitle,
        sidebarView: s.sidebarView,
      }),
    },
  ),
);

/**
 * Every backend tool in slides_tools.py that persists a deck change: must
 * stay in sync with that file's `slides_tools()` list. Missing one here means a real
 * edit (e.g. insert_slide) never triggers a Files/version refresh: the
 * chat-driven write succeeds, but the composer strip goes stale until the
 * user does something else that happens to match.
 *
 * Also accepts any tool whose JSON output is a shipped deck publish
 * (ok + nexus_shipped + slug), so product tools that create/write under the
 * hood still refresh the open preview without a name allowlist.
 */
const SLIDES_WRITE_TOOLS = new Set([
  'create_deck',
  'rename_deck',
  'add_slide',
  'set_slots',
  'change_layout',
  'move_slide',
  'duplicate_slide',
  'delete_slide',
]);

export function isSlidesWriteTool(
  rawName: string | null | undefined,
  output?: string | null,
): boolean {
  const raw = (rawName || '').toLowerCase().replace(/[\s-]+/g, '_');
  if (SLIDES_WRITE_TOOLS.has(raw)) {
    return true;
  }
  if (!output || !output.trim()) return false;
  try {
    const parsed = JSON.parse(output) as Record<string, unknown>;
    if (!parsed || typeof parsed !== 'object' || parsed.error) return false;
    const slug = typeof parsed.slug === 'string' ? parsed.slug.trim() : '';
    return Boolean(slug) && parsed.ok === true && parsed.nexus_shipped === true;
  } catch {
    return false;
  }
}

export function dispatchSlidesDeckUpdated(detail: SlidesDeckUpdatedDetail = {}) {
  if (typeof window === 'undefined') return;
  // The write happened elsewhere (Abi's tool, another client): the gallery lists are read again.
  invalidateOfficeProjects('slides');
  window.dispatchEvent(
    new CustomEvent<SlidesDeckUpdatedDetail>(SLIDES_DECK_UPDATED_EVENT, { detail }),
  );
  useSlidesStore.getState().requestDeckRefresh(detail.slug ?? null);
}
