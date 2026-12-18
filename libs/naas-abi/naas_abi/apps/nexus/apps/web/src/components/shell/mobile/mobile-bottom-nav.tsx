'use client';

import { Code, Files, LayoutGrid, MessageSquare, MoreHorizontal } from 'lucide-react';
import { usePathname, useRouter } from 'next/navigation';
import { cn } from '@/lib/utils';
import { useFeature } from '@/hooks/use-feature';
import { useFeatureEntryPath } from '@/hooks/use-feature-entry-path';
import { useWorkspaceStore } from '@/stores/workspace';
import { getWorkspacePath } from '../sidebar/utils';
import { mobileNavTarget } from './mobile-nav-target';

type MobileTab = 'apps' | 'code' | 'files' | 'chat' | 'more';

type TabDef = {
  id: MobileTab;
  label: string;
  icon: React.ReactNode;
  href?: string;
  feature?: 'apps' | 'code' | 'files' | 'chat';
};

const TABS: TabDef[] = [
  { id: 'apps', label: 'Apps', icon: <LayoutGrid size={20} />, href: '/apps' },
  { id: 'code', label: 'Code', icon: <Code size={20} />, href: '/code', feature: 'code' },
  { id: 'files', label: 'Files', icon: <Files size={20} />, href: '/files', feature: 'files' },
  { id: 'chat', label: 'Chat', icon: <MessageSquare size={20} />, href: '/chat', feature: 'chat' },
  { id: 'more', label: 'More', icon: <MoreHorizontal size={20} /> },
];

interface MobileBottomNavProps {
  moreOpen: boolean;
  onMoreToggle: () => void;
}

export function MobileBottomNav({ moreOpen, onMoreToggle }: MobileBottomNavProps) {
  const router = useRouter();
  const pathname = usePathname();
  const currentWorkspaceId = useWorkspaceStore((s) => s.currentWorkspaceId);
  const setActivePanelSection = useWorkspaceStore((s) => s.setActivePanelSection);
  const setActiveConversation = useWorkspaceStore((s) => s.setActiveConversation);
  const setMobilePendingChatSlug = useWorkspaceStore((s) => s.setMobilePendingChatSlug);
  const featureEntryPath = useFeatureEntryPath();

  const canApps = useFeature('apps');
  const canCode = useFeature('code');
  const canFiles = useFeature('files');
  const canChat = useFeature('chat');

  const enabled = (feature?: TabDef['feature']) => {
    if (!feature) return true;
    if (feature === 'apps') return !!canApps;
    if (feature === 'code') return !!canCode;
    if (feature === 'files') return !!canFiles;
    if (feature === 'chat') return !!canChat;
    return true;
  };

  const isTabActive = (tab: TabDef) => {
    if (tab.id === 'more') return moreOpen;
    if (tab.id === 'apps') return pathname.includes('/apps');
    if (tab.id === 'code') return pathname.includes('/code') || pathname.includes('/lab');
    if (tab.id === 'files') return pathname.includes('/files');
    if (tab.id === 'chat') return pathname.includes('/chat');
    return false;
  };

  const handleTab = (tab: TabDef) => {
    const { id: section, href } = tab;
    if (section === 'more' || !href) {
      onMoreToggle();
      return;
    }
    if (moreOpen) onMoreToggle();

    if (section === 'chat') {
      // The list, unless the page Chat was left on is a thread.
      setActiveConversation(null);
      setMobilePendingChatSlug(null);
    }
    setActivePanelSection(section);
    // The feature's last page in this tab, else its top; its top when it is already shown.
    router.push(mobileNavTarget(getWorkspacePath(currentWorkspaceId, href), pathname, featureEntryPath));
  };

  return (
    <nav
      className="flex flex-shrink-0 items-stretch border-t border-border/60 bg-background/95 backdrop-blur supports-[backdrop-filter]:bg-background/80"
      style={{ paddingBottom: 'env(safe-area-inset-bottom, 0px)' }}
      aria-label="Primary"
    >
      {TABS.filter((t) => enabled(t.feature)).map((tab) => {
        const active = isTabActive(tab);
        return (
          <button
            key={tab.id}
            type="button"
            onClick={() => handleTab(tab)}
            className={cn(
              'mobile-bottom-nav-tab flex min-h-[52px] flex-1 flex-col items-center justify-center gap-1 py-2 text-sm font-medium transition-colors',
              active ? 'text-workspace-accent' : 'text-muted-foreground'
            )}
          >
            <span className={cn(active && 'text-workspace-accent')}>{tab.icon}</span>
            <span>{tab.label}</span>
          </button>
        );
      })}
    </nav>
  );
}
