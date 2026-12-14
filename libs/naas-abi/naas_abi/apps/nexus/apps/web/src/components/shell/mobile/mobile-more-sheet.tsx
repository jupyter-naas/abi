'use client';

import { createPortal } from 'react-dom';
import {
  Search, BrainCircuit, Database, Map, Presentation, FileText, Table2, Network, Store,
  Settings, X, Home, GraphStar, Bot, Kanban,
} from 'lucide-react';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { cn } from '@/lib/utils';
import { useFeature } from '@/hooks/use-feature';
import { useFeatureEntryPath } from '@/hooks/use-feature-entry-path';
import { useSettingsHref } from '@/hooks/use-avatar-settings-links';
import { useWorkspaceStore, type SidebarSection } from '@/stores/workspace';
import { getWorkspacePath } from '../sidebar/utils';
import { shellTokens } from '../tokens';
import { mobileNavTarget } from './mobile-nav-target';
import { VectorsIcon } from '@/components/vectors/vectors-icon';

type MoreItem = {
  id: string;
  label: string;
  icon: React.ReactNode;
  href: string;
  section?: SidebarSection | null;
  feature?:
    | 'maps'
    | 'search'
    | 'ontology'
    | 'graph'
    | 'datasets'
    | 'vectors'
    | 'slides'
    | 'documents'
    | 'sheets'
    | 'orchestrations'
    | 'marketplace'
    | 'agent_session'
    | 'work';
};

const MORE_ITEMS: MoreItem[] = [
  { id: 'home', label: 'Home', icon: <Home size={18} />, href: '/home', section: 'home' },
  { id: 'agent-sessions', label: 'Agent sessions', icon: <Bot size={18} />, href: '/agent-sessions', section: 'agent-sessions', feature: 'agent_session' },
  { id: 'work', label: 'Work', icon: <Kanban size={18} />, href: '/work', section: 'work', feature: 'work' },
  { id: 'maps', label: 'Maps', icon: <Map size={18} />, href: '/maps', section: 'maps', feature: 'maps' },
  { id: 'search', label: 'Search', icon: <Search size={18} />, href: '/search', section: 'search', feature: 'search' },
  { id: 'ontology', label: 'Ontology', icon: <BrainCircuit size={18} />, href: '/ontology', section: 'ontology', feature: 'ontology' },
  { id: 'graph', label: 'Knowledge Graph', icon: <GraphStar size={18} />, href: '/graph/explorer', section: 'graph', feature: 'graph' },
  { id: 'datasets', label: 'Datasets', icon: <Database size={18} />, href: '/datasets', section: 'datasets', feature: 'datasets' },
  { id: 'vectors', label: 'Vectors', icon: <VectorsIcon size={18} />, href: '/vectors', section: 'vectors', feature: 'vectors' },
  { id: 'slides', label: 'Slides', icon: <Presentation size={18} />, href: '/slides', section: 'slides', feature: 'slides' },
  { id: 'documents', label: 'Documents', icon: <FileText size={18} />, href: '/documents', section: 'documents', feature: 'documents' },
  { id: 'sheets', label: 'Sheets', icon: <Table2 size={18} />, href: '/sheets', section: 'sheets', feature: 'sheets' },
  { id: 'orchestrations', label: 'Orchestrations', icon: <Network size={18} />, href: '/orchestrations', section: 'orchestrations', feature: 'orchestrations' },
  { id: 'marketplace', label: 'Marketplace', icon: <Store size={18} />, href: '/marketplace', section: 'marketplace', feature: 'marketplace' },
  // The last Settings page of this tab (`useSettingsHref`), else the list of Settings, every
  // level the caller may open (Account at least): no column.
  { id: 'settings', label: 'Settings', icon: <Settings size={18} />, href: '/settings' },
];

interface MobileMoreSheetProps {
  open: boolean;
  onClose: () => void;
}

export function MobileMoreSheet({ open, onClose }: MobileMoreSheetProps) {
  const [mounted, setMounted] = useState(false);
  const router = useRouter();
  const pathname = usePathname() ?? '';
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);

  const canMaps = useFeature('maps');
  const canSearch = useFeature('search');
  const canOntology = useFeature('ontology');
  const canGraph = useFeature('graph');
  const canDatasets = useFeature('datasets');
  const canVectors = useFeature('vectors');
  const canSlides = useFeature('slides');
  const canDocuments = useFeature('documents');
  const canSheets = useFeature('sheets');
  const canOrchestrations = useFeature('orchestrations');
  const canMarketplace = useFeature('marketplace');
  const canAgentSessions = useFeature('agent_session');
  const canWork = useFeature('work');
  const featureEntryPath = useFeatureEntryPath();
  const settingsHref = useSettingsHref({ mobile: true });

  useEffect(() => setMounted(true), []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!mounted || !open) return null;

  const enabled = (item: MoreItem) => {
    if (!item.feature) return true;
    if (item.feature === 'maps') return !!canMaps;
    if (item.feature === 'search') return !!canSearch;
    if (item.feature === 'ontology') return !!canOntology;
    if (item.feature === 'graph') return !!canGraph;
    if (item.feature === 'datasets') return !!canDatasets;
    if (item.feature === 'vectors') return !!canVectors;
    if (item.feature === 'slides') return !!canSlides;
    if (item.feature === 'documents') return !!canDocuments;
    if (item.feature === 'sheets') return !!canSheets;
    if (item.feature === 'orchestrations') return !!canOrchestrations;
    if (item.feature === 'marketplace') return !!canMarketplace;
    if (item.feature === 'agent_session') return !!canAgentSessions;
    if (item.feature === 'work') return !!canWork;
    return true;
  };

  const handleItem = (item: MoreItem) => {
    setActivePanelSection(item.id === 'home' ? null : item.section ?? null);
    // Settings: its last page, at any level. A feature: its last page in this tab, else its
    // top; its top when it is already shown.
    router.push(
      item.id === 'settings'
        ? settingsHref
        : mobileNavTarget(getWorkspacePath(currentWorkspaceId, item.href), pathname, featureEntryPath)
    );
    onClose();
  };

  return createPortal(
    // data-org-branded: the portal escapes the shell, where the radius token lives.
    <div
      className="fixed inset-0 z-[300]"
      role="dialog"
      aria-modal="true"
      aria-label="More"
      data-org-branded="true"
    >
      <button
        type="button"
        className="absolute inset-0 bg-black/40"
        aria-label="Close"
        onClick={onClose}
      />
      <div
        className={cn(
          'absolute inset-x-0 bottom-0 border border-border/60 bg-background shadow-xl',
          'animate-in slide-in-from-bottom duration-200'
        )}
        style={{ paddingBottom: 'env(safe-area-inset-bottom, 0px)' }}
      >
        <div className="flex items-center justify-between px-4 pt-3 pb-2">
          <span className="text-sm font-semibold">More</span>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground"
            aria-label="Close more menu"
          >
            <X size={18} />
          </button>
        </div>
        <div className="grid grid-cols-3 gap-1 px-3 pb-4">
          {MORE_ITEMS.filter(enabled).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => handleItem(item)}
              className="flex flex-col items-center gap-1.5 px-2 py-3 text-muted-foreground transition-colors hover:text-workspace-accent"
            >
              <span className="flex h-10 w-10 items-center justify-center">
                {item.icon}
              </span>
              <span className={shellTokens.mobile.moreSheet.gridLabel}>{item.label}</span>
            </button>
          ))}
        </div>
      </div>
    </div>,
    document.body
  );
}
