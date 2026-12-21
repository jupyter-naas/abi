'use client';

import { List } from 'lucide-react';
import { DOCUMENTS_KIND } from '@/components/office/office-kinds';
import { DocumentsOutline } from '@/components/documents/documents-filmstrip';
import { clampSectionIndex, parseDocumentsOutline } from '@/components/documents/documents-outline';
import { openDocumentsAgentPane } from '@/lib/create-documents-project';
import { patchDocumentsProject } from '@/lib/documents-project-actions';
import { DOCUMENTS_UPDATED_EVENT, useDocumentsStore, type DocumentsSidebarView } from '@/stores/documents';
import { msg } from '@/i18n/message';
import { OfficeSection, type OfficeSectionConfig } from './office-section';

export const DOCUMENTS_SECTION: OfficeSectionConfig<DocumentsSidebarView> = {
  kind: DOCUMENTS_KIND,
  useStore: useDocumentsStore,
  updatedEvent: DOCUMENTS_UPDATED_EVENT,
  label: msg('shell.sidebar.office.documents.label'),
  description: msg('shell.sidebar.office.documents.description'),
  search: {
    label: msg('shell.sidebar.office.documents.searchLabel'),
    placeholder: msg('shell.sidebar.office.documents.searchPlaceholder'),
  },
  views: {
    tree: { id: 'documents', label: msg('shell.sidebar.office.documents.treeView') },
    detail: {
      id: 'outline',
      label: msg('shell.sidebar.office.documents.detailView'),
      icon: <List size={14} />,
      loading: msg('shell.sidebar.office.documents.detailLoading'),
      empty: msg('shell.sidebar.office.documents.detailEmpty'),
    },
  },
  patch: patchDocumentsProject,
  openAgentPane: openDocumentsAgentPane,
  recoverList: true,
};

/** Documents sidebar: the file tree, or the open document's headings. */
export function DocumentsSection(props: { collapsed: boolean; detailOnly?: boolean; phoneList?: boolean }) {
  const outline = useDocumentsStore((s) => s.outline);
  const selectedIndex = useDocumentsStore((s) => s.selectedIndex);
  const setSelectedIndex = useDocumentsStore((s) => s.setSelectedIndex);
  const reorder = useDocumentsStore((s) => s.reorderOpenDocument);
  return (
    <OfficeSection
      {...props}
      config={DOCUMENTS_SECTION}
      hasOpenSession={Boolean(outline)}
      renderDetail={() => {
        if (!outline?.html) return null;
        const sections = parseDocumentsOutline(outline.html);
        return (
          <DocumentsOutline
            html={outline.html}
            workspaceId={outline.workspaceId}
            slug={outline.slug}
            sections={sections}
            selectedIndex={clampSectionIndex(selectedIndex, sections.length)}
            disabled={outline.disabled}
            onSelect={setSelectedIndex}
            onReorder={(fromIndex, toIndex) => reorder?.(fromIndex, toIndex)}
          />
        );
      }}
    />
  );
}
