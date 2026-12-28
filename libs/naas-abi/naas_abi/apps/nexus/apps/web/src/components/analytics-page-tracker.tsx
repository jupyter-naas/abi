'use client';

import { usePathname } from 'next/navigation';
import { useEffect, useRef } from 'react';
import { pageScope, trackEvent, trackPageView } from '@/lib/analytics-tracking';
import { useAuthStore } from '@/stores/auth';

// Wait for tenant-context.tsx to finish rewriting document.title (it
// re-applies at 100/300/600ms) so the tracked page_title reflects the
// destination page, not the previous one.
const TITLE_SETTLE_MS = 700;

export function AnalyticsPageTracker() {
  const pathname = usePathname();
  const signedIn = useAuthStore((state) => Boolean(state.csrfToken) && !state.view);
  const userId = useAuthStore((state) => state.user?.id);
  const lastTracked = useRef<{ pathname: string; userId: string | undefined; workspaceId?: string } | null>(null);

  useEffect(() => {
    if (!signedIn) {
      lastTracked.current = null;
      return;
    }
    if (!pathname || (lastTracked.current?.pathname === pathname && lastTracked.current.userId === userId)) return;

    const handle = setTimeout(() => {
      const scope = pageScope(pathname);
      const context = {
        page_path: pathname,
        page_title: document.title.split(' | ')[0],
        ...scope,
      };
      if (scope.workspace_id && (lastTracked.current?.workspaceId !== scope.workspace_id || lastTracked.current?.userId !== userId)) {
        trackEvent('workspace_opened', context);
      }
      trackPageView(context);
      lastTracked.current = { pathname, userId, workspaceId: scope.workspace_id };
    }, TITLE_SETTLE_MS);

    return () => clearTimeout(handle);
  }, [pathname, signedIn, userId]);

  return null;
}
