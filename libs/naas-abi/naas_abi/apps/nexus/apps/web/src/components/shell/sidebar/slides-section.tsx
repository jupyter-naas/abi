'use client';

import { LayoutGrid } from 'lucide-react';
import { SLIDES_KIND } from '@/components/office/office-kinds';
import { SlidesFilmstrip } from '@/components/slides/slides-filmstrip';
import { clampSlideIndex, parseSlidesOutline } from '@/components/slides/slides-outline';
import { openSlidesAgentPane } from '@/lib/create-slides-project';
import { patchSlidesProject } from '@/lib/slides-project-actions';
import { SLIDES_DECK_UPDATED_EVENT, useSlidesStore, type SlidesSidebarView } from '@/stores/slides';
import { msg } from '@/i18n/message';
import { OfficeSection, type OfficeSectionConfig } from './office-section';

export const SLIDES_SECTION: OfficeSectionConfig<SlidesSidebarView> = {
  kind: SLIDES_KIND,
  useStore: useSlidesStore,
  updatedEvent: SLIDES_DECK_UPDATED_EVENT,
  label: msg('shell.sidebar.office.slides.label'),
  description: msg('shell.sidebar.office.slides.description'),
  search: {
    label: msg('shell.sidebar.office.slides.searchLabel'),
    placeholder: msg('shell.sidebar.office.slides.searchPlaceholder'),
  },
  views: {
    tree: { id: 'decks', label: msg('shell.sidebar.office.slides.treeView') },
    detail: {
      id: 'filmstrip',
      label: msg('shell.sidebar.office.slides.detailView'),
      icon: <LayoutGrid size={14} />,
      loading: msg('shell.sidebar.office.slides.detailLoading'),
      empty: msg('shell.sidebar.office.slides.detailEmpty'),
    },
  },
  patch: patchSlidesProject,
  openAgentPane: openSlidesAgentPane,
};

/** Slides sidebar: the file tree, or the open deck's slides. */
export function SlidesSection(props: { collapsed: boolean; detailOnly?: boolean; phoneList?: boolean }) {
  const filmstrip = useSlidesStore((s) => s.filmstrip);
  const selectedIndex = useSlidesStore((s) => s.selectedIndex);
  const setSelectedIndex = useSlidesStore((s) => s.setSelectedIndex);
  const reorder = useSlidesStore((s) => s.reorderOpenDeck);
  return (
    <OfficeSection
      {...props}
      config={SLIDES_SECTION}
      hasOpenSession={Boolean(filmstrip)}
      renderDetail={() => {
        if (!filmstrip?.html) return null;
        const slides = parseSlidesOutline(filmstrip.html);
        return (
          <SlidesFilmstrip
            html={filmstrip.html}
            workspaceId={filmstrip.workspaceId}
            slug={filmstrip.slug}
            slides={slides}
            selectedIndex={clampSlideIndex(selectedIndex, slides.length)}
            disabled={filmstrip.disabled}
            failing={filmstrip.failing}
            onSelect={setSelectedIndex}
            onReorder={(fromIndex, toIndex) => reorder?.(fromIndex, toIndex)}
          />
        );
      }}
    />
  );
}
