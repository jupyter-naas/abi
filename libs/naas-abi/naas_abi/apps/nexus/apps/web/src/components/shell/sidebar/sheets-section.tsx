'use client';

import { LayoutGrid } from 'lucide-react';
import { SHEETS_KIND } from '@/components/office/office-kinds';
import { SheetsFilmstrip } from '@/components/sheets/sheets-filmstrip';
import { clampTabIndex, parseWorkbookTabs } from '@/components/sheets/sheets-outline';
import { openSheetsAgentPane } from '@/lib/create-sheets-project';
import { patchSheetsProject } from '@/lib/sheets-project-actions';
import { SHEETS_DECK_UPDATED_EVENT, useSheetsStore, type SheetsSidebarView } from '@/stores/sheets';
import { msg } from '@/i18n/message';
import { OfficeSection, type OfficeSectionConfig } from './office-section';

export const SHEETS_SECTION: OfficeSectionConfig<SheetsSidebarView> = {
  kind: SHEETS_KIND,
  useStore: useSheetsStore,
  updatedEvent: SHEETS_DECK_UPDATED_EVENT,
  label: msg('shell.sidebar.office.sheets.label'),
  description: msg('shell.sidebar.office.sheets.description'),
  search: {
    label: msg('shell.sidebar.office.sheets.searchLabel'),
    placeholder: msg('shell.sidebar.office.sheets.searchPlaceholder'),
  },
  views: {
    tree: { id: 'sheets', label: msg('shell.sidebar.office.sheets.treeView') },
    detail: {
      id: 'filmstrip',
      label: msg('shell.sidebar.office.sheets.detailView'),
      icon: <LayoutGrid size={14} />,
      loading: msg('shell.sidebar.office.sheets.detailLoading'),
      empty: msg('shell.sidebar.office.sheets.detailEmpty'),
    },
  },
  patch: patchSheetsProject,
  openAgentPane: openSheetsAgentPane,
};

/** Sheets sidebar: the file tree, or the open workbook's tabs. */
export function SheetsSection(props: { collapsed: boolean; detailOnly?: boolean; phoneList?: boolean }) {
  const filmstrip = useSheetsStore((s) => s.filmstrip);
  const selectedIndex = useSheetsStore((s) => s.selectedIndex);
  const setSelectedIndex = useSheetsStore((s) => s.setSelectedIndex);
  const reorder = useSheetsStore((s) => s.reorderOpenWorkbook);
  return (
    <OfficeSection
      {...props}
      config={SHEETS_SECTION}
      hasOpenSession={Boolean(filmstrip)}
      renderDetail={() => {
        if (!filmstrip?.html) return null;
        const tabs = parseWorkbookTabs(filmstrip.html);
        return (
          <SheetsFilmstrip
            html={filmstrip.html}
            workspaceId={filmstrip.workspaceId}
            slug={filmstrip.slug}
            tabs={tabs}
            selectedIndex={clampTabIndex(selectedIndex, tabs.length)}
            disabled={filmstrip.disabled}
            onSelect={setSelectedIndex}
            onReorder={(fromIndex, toIndex) => reorder?.(fromIndex, toIndex)}
          />
        );
      }}
    />
  );
}
