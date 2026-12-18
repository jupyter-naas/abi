'use client';

import { useEffect } from 'react';
import { useParams } from 'next/navigation';
import { Header } from '@/components/shell/header';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { useCodeStore, useEnsureSelectedRepo } from '@/stores/code';
import { usePlatformStatusStore } from '@/stores/platform-status';
import { useWorkspaceStore } from '@/stores/workspace';

// The Code sub-app navigation (Workspaces / Branches / Pull requests + repo
// selector) lives in the left section panel (see code-section.tsx), like the
// Knowledge Graph section. We still render the shared top Header for Abi + user
// menu. Branch / API / Coder live in PlatformStatusFooter.
export default function CodeLayout({ children }: { children: React.ReactNode }) {
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  useEnsureSelectedRepo(workspaceId);
  const isMobile = useIsMobile();

  // Every Code page opens with its column (the repositories) and its title, as /code and
  // /code/pulls do through their redirects: a page loaded straight (/code/new) would
  // otherwise keep the column closed. A column the chat pane holds closed stays closed.
  useEffect(() => {
    if (isMobile) return;
    const ws = useWorkspaceStore.getState();
    if (ws.activePanelSection === null && !ws.deferPanelToPane('code')) ws.setActivePanelSection('code');
  }, [isMobile]);

  useEffect(() => {
    usePlatformStatusStore.getState().setRefresh({
      onRefresh: () => {
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('nexus-code-refresh'));
        }
      },
      title: 'Refresh Code view',
    });
    return () => {
      usePlatformStatusStore.getState().clearRefresh();
      useCodeStore.getState().clearRuntimeMeta();
    };
  }, []);

  return (
    <div className="flex h-full flex-col">
      <Header title="Code" />
      <div className="min-h-0 flex-1">{children}</div>
    </div>
  );
}
