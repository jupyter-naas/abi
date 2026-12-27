'use client';

import { useEffect } from 'react';
import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Header } from '@/components/shell/header';
import { useNavText } from '@/components/shell/nav-registry';
import { useCodeStore, useEnsureSelectedRepo } from '@/stores/code';
import { usePlatformStatusStore } from '@/stores/platform-status';

// The Code sub-app navigation (Workspaces / Branches / Pull requests + repo
// selector) lives in the left section panel (see code-section.tsx), like the
// Knowledge Graph section. We still render the shared top Header for Abi + user
// menu. Branch / API / Coder live in PlatformStatusFooter.
/** The Code shell (the server `layout.tsx` gives it the `code` namespace). */
export function CodeLayout({ children }: { children: React.ReactNode }) {
  const t = useTranslations('code.layout');
  const nav = useNavText();
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  useEnsureSelectedRepo(workspaceId);
  const refreshTitle = t('refresh');

  useEffect(() => {
    usePlatformStatusStore.getState().setRefresh({
      onRefresh: () => {
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('nexus-code-refresh'));
        }
      },
      title: refreshTitle,
    });
    return () => usePlatformStatusStore.getState().clearRefresh();
  }, [refreshTitle]);

  useEffect(() => () => useCodeStore.getState().clearRuntimeMeta(), []);

  return (
    <div className="flex h-full flex-col">
      <Header title={nav.label('code')} />
      <div className="min-h-0 flex-1">{children}</div>
    </div>
  );
}
