'use client';

import { useEffect } from 'react';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { Loader2 } from 'lucide-react';
import { useEnsureSelectedRepo } from '@/stores/code';

/**
 * A Code tab's old cross-repo path (/code/pulls, /code/branches) opens that tab of the
 * selected repository (/code/r/{owner}/{repo}/{tab}), so it gets the repository's title
 * and tabs. The query string is kept (e.g. ?new=1&source=… deep-links to a new pull request).
 */
export function SelectedRepoRedirect({ tab }: { tab: string }) {
  const params = useParams();
  const search = useSearchParams();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const repoId = useEnsureSelectedRepo(workspaceId);

  useEffect(() => {
    if (!workspaceId || !repoId) return;
    const qs = search.toString();
    router.replace(`/workspace/${workspaceId}/code/r/${repoId}/${tab}${qs ? `?${qs}` : ''}`);
  }, [workspaceId, repoId, router, search, tab]);

  return (
    <div className="flex h-full items-center justify-center gap-2 text-sm text-muted-foreground">
      <Loader2 size={16} className="animate-spin" /> Redirecting…
    </div>
  );
}
