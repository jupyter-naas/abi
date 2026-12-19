'use client';

import { useEffect } from 'react';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { Loading } from '@/components/ui/spinner';
import { useCodeStore } from '@/stores/code';

/**
 * A Code tab's old cross-repo path (/code/pulls, /code/branches) opens that tab of the
 * selected repository (/code/r/{owner}/{repo}/{tab}), so it gets the repository's title
 * and tabs. The query string is kept (e.g. ?new=1&source=… deep-links to a new pull request).
 * The Code layout seeds the selected repository (`useEnsureSelectedRepo`).
 */
export function SelectedRepoRedirect({ tab }: { tab: string }) {
  const params = useParams();
  const search = useSearchParams();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const repoId = useCodeStore((s) => s.selectedRepoId);

  useEffect(() => {
    if (!workspaceId || !repoId) return;
    const qs = search.toString();
    router.replace(`/workspace/${workspaceId}/code/r/${repoId}/${tab}${qs ? `?${qs}` : ''}`);
  }, [workspaceId, repoId, router, search, tab]);

  return <Loading label="Redirecting…" className="h-full" />;
}
