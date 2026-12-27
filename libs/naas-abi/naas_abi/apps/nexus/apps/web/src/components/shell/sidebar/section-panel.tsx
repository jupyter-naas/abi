'use client';

import dynamic from 'next/dynamic';
import { usePathname } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { useWorkspaceStore, type SidebarSection } from '@/stores/workspace';
import { useFeature } from '@/hooks/use-feature';
import { ColumnResizeHandle, useColumnResize } from '@/components/ui/split-pane';
import { panelSectionOnPage } from '../home-route';
import { useInShellDrawer } from '../shell-panes';

// Rendered by next/dynamic as a component while a section's code loads.
function SectionLoading() {
  const t = useTranslations('shell.sidebar.panel');
  const tc = useTranslations('common');
  return <div className="px-2 py-3 text-xs text-muted-foreground">{tc('loading')}</div>;
}
const sectionLoading = () => <SectionLoading />;

const ChatSection = dynamic(
  () => import('@/app/workspace/[workspaceId]/chat/components/chat-section').then((m) => m.ChatSection),
  { ssr: false, loading: sectionLoading },
);
const MapsSection = dynamic(() => import('./maps-section').then((m) => m.MapsSection), {
  ssr: false,
  loading: sectionLoading,
});
const SearchSection = dynamic(() => import('./search-section').then((m) => m.SearchSection), {
  ssr: false,
  loading: sectionLoading,
});
const FilesSection = dynamic(() => import('./files-section').then((m) => m.FilesSection), {
  ssr: false,
  loading: sectionLoading,
});
const DatasetsSection = dynamic(() => import('./datasets-section').then((m) => m.DatasetsSection), {
  ssr: false,
  loading: sectionLoading,
});
const VectorsSection = dynamic(() => import('./vectors-section').then((m) => m.VectorsSection), {
  ssr: false,
  loading: sectionLoading,
});
const OntologySection = dynamic(() => import('./ontology-section').then((m) => m.OntologySection), {
  ssr: false,
  loading: sectionLoading,
});
const KnowledgeGraphSection = dynamic(
  () => import('./knowledge-graph-section').then((m) => m.KnowledgeGraphSection),
  { ssr: false, loading: sectionLoading },
);
const CodeSection = dynamic(() => import('./code-section').then((m) => m.CodeSection), {
  ssr: false,
  loading: sectionLoading,
});
const SlidesSection = dynamic(() => import('./slides-section').then((m) => m.SlidesSection), {
  ssr: false,
  loading: sectionLoading,
});
const DocumentsSection = dynamic(
  () => import('./documents-section').then((m) => m.DocumentsSection),
  { ssr: false, loading: sectionLoading },
);
const SheetsSection = dynamic(() => import('./sheets-section').then((m) => m.SheetsSection), {
  ssr: false,
  loading: sectionLoading,
});
const OrchestrationsSection = dynamic(
  () => import('./orchestrations-section').then((m) => m.OrchestrationsSection),
  { ssr: false, loading: sectionLoading },
);
const WorkSection = dynamic(
  () => import('./work-section').then((m) => m.WorkSection),
  { ssr: false, loading: sectionLoading },
);
const AgentSessionsSection = dynamic(
  () => import('./agent-sessions-section').then((m) => m.AgentSessionsSection),
  { ssr: false, loading: sectionLoading },
);
const MarketplaceSection = dynamic(
  () => import('./marketplace-section').then((m) => m.MarketplaceSection),
  { ssr: false, loading: sectionLoading },
);
const AppsSection = dynamic(() => import('./apps-section').then((m) => m.AppsSection), {
  ssr: false,
  loading: sectionLoading,
});
const WorkspacesSection = dynamic(
  () => import('./workspaces-section').then((m) => m.WorkspacesSection),
  { ssr: false, loading: sectionLoading },
);

/** Same import paths as the dynamic() calls above, so a hover warms the chunk next/dynamic will use. */
const SECTION_CHUNK: Partial<Record<SidebarSection, () => Promise<unknown>>> = {
  chat: () => import('@/app/workspace/[workspaceId]/chat/components/chat-section'),
  maps: () => import('./maps-section'),
  search: () => import('./search-section'),
  files: () => import('./files-section'),
  datasets: () => import('./datasets-section'),
  vectors: () => import('./vectors-section'),
  ontology: () => import('./ontology-section'),
  graph: () => import('./knowledge-graph-section'),
  code: () => import('./code-section'),
  slides: () => import('./slides-section'),
  documents: () => import('./documents-section'),
  sheets: () => import('./sheets-section'),
  work: () => import('./work-section'),
  orchestrations: () => import('./orchestrations-section'),
  'agent-sessions': () => import('./agent-sessions-section'),
  marketplace: () => import('./marketplace-section'),
  apps: () => import('./apps-section'),
  workspaces: () => import('./workspaces-section'),
};

export function prefetchSectionPanel(section: SidebarSection) {
  void SECTION_CHUNK[section]?.();
}

function SectionContent({ section }: { section: SidebarSection }) {
  const canMaps = useFeature('maps');
  const canChat = useFeature('chat');
  const canFiles = useFeature('files');
  const canDatasets = useFeature('datasets');
  const canVectors = useFeature('vectors');
  const canMarketplace = useFeature('marketplace');
  const canSearch = useFeature('search');
  const canOntology = useFeature('ontology');
  const canGraph = useFeature('graph');
  const canSlides = useFeature('slides');
  const canDocuments = useFeature('documents');
  const canSheets = useFeature('sheets');
  const canWork = useFeature('work');
  const canOrchestrations = useFeature('orchestrations');
  const canAgentSessions = useFeature('agent_session');

  if (section === 'maps' && canMaps) return <MapsSection collapsed={false} detailOnly />;
  if (section === 'search' && canSearch) return <SearchSection collapsed={false} detailOnly />;
  if (section === 'chat' && canChat) return <ChatSection collapsed={false} detailOnly />;
  if (section === 'agent-sessions' && canAgentSessions) return <AgentSessionsSection />;
  if (section === 'ontology' && canOntology) return <OntologySection collapsed={false} detailOnly />;
  if (section === 'graph' && canGraph) return <KnowledgeGraphSection collapsed={false} detailOnly />;
  if (section === 'files' && canFiles) return <FilesSection collapsed={false} detailOnly />;
  if (section === 'datasets' && canDatasets) return <DatasetsSection collapsed={false} detailOnly />;
  if (section === 'vectors' && canVectors) return <VectorsSection collapsed={false} detailOnly />;
  if (section === 'code') return <CodeSection collapsed={false} detailOnly />;
  if (section === 'slides' && canSlides) return <SlidesSection collapsed={false} detailOnly />;
  if (section === 'documents' && canDocuments) return <DocumentsSection collapsed={false} detailOnly />;
  if (section === 'sheets' && canSheets) return <SheetsSection collapsed={false} detailOnly />;
  if (section === 'work' && canWork) return <WorkSection />;
  if (section === 'orchestrations' && canOrchestrations) return <OrchestrationsSection collapsed={false} detailOnly />;
  if (section === 'apps') return <AppsSection collapsed={false} detailOnly />;
  if (section === 'marketplace' && canMarketplace) return <MarketplaceSection collapsed={false} detailOnly />;
  // Opened by the workspace mark (workspace-switcher.tsx).
  if (section === 'workspaces') return <WorkspacesSection />;
  return null;
}

/**
 * The active section's title used to live in its own row here; it now
 * renders in TopNav (spanning the full app width) so it lines up with the
 * workspace mark instead of duplicating a header per column. See topnav.tsx.
 */
export function SectionPanel() {
  // In a tablet drawer (#2101): capped by the drawer, opaque, no resize handle.
  const drawer = useInShellDrawer();
  const storedPanelSection = useWorkspaceStore((s) => s.activePanelSection);
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const pathname = usePathname();
  // Home is a desk: no column there, whatever the store still holds.
  const activePanelSection = panelSectionOnPage(storedPanelSection, pathname, currentWorkspaceId);
  const sectionPanelWidth = useWorkspaceStore((s) => s.sectionPanelWidth);
  const setSectionPanelWidth = useWorkspaceStore((s) => s.setSectionPanelWidth);
  const isOpen = activePanelSection !== null;
  const { isDragging, handleDragStart } = useColumnResize(sectionPanelWidth, setSectionPanelWidth);
  const t = useTranslations('shell.sidebar.panel');

  return (
    <>
      {isDragging && <div className="fixed inset-0 z-50 cursor-col-resize" />}
      <div
        className={cn(
          'flex flex-col border-e border-border/50 overflow-hidden flex-shrink-0',
          drawer ? 'max-w-full bg-background' : 'glass',
          !isDragging && !drawer && 'transition-[width] duration-300',
          !isOpen && 'w-0 border-e-0'
        )}
        style={isOpen ? { width: sectionPanelWidth } : undefined}
      >
        {isOpen && activePanelSection && (
          <nav
            className={cn(
              'flex min-h-0 flex-1 flex-col p-2',
              // Workspaces owns its own list scroll so the search bar can
              // stay pinned and clip rows. Other sections still scroll here.
              activePanelSection === 'workspaces' ? 'overflow-hidden' : 'overflow-y-auto',
            )}
          >
            <SectionContent section={activePanelSection} />
          </nav>
        )}
      </div>
      {isOpen && !drawer && (
        <ColumnResizeHandle onMouseDown={handleDragStart} label={t('resizeColumn')} isActive={isDragging} />
      )}
    </>
  );
}
