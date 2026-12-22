'use client';

import { useEffect } from 'react';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Loading } from '@/components/ui/spinner';
import { useCodeStore } from '@/stores/code';

/**
 * Where a Code tab's old cross-repo path goes: that tab of the selected repository, else,
 * once the workspace's default repository was asked for and there is none, the Code home.
 * Null while it is still being asked for.
 */
export function selectedRepoTarget({
  workspaceId,
  repoId,
  defaultRepoChecked,
  tab,
  query,
}: {
  workspaceId: string;
  repoId: string;
  defaultRepoChecked: boolean;
  tab: string;
  query: string;
}): string | null {
  if (!workspaceId) return null;
  if (repoId) return `/workspace/${workspaceId}/code/r/${repoId}/${tab}${query ? `?${query}` : ''}`;
  return defaultRepoChecked ? `/workspace/${workspaceId}/code` : null;
}

/**
 * A Code tab's old cross-repo path (/code/pulls, /code/branches) opens that tab of the
 * selected repository (/code/r/{owner}/{repo}/{tab}), so it gets the repository's title
 * and tabs. The query string is kept (e.g. ?new=1&source=… deep-links to a new pull request).
 * The Code layout seeds the selected repository (`useEnsureSelectedRepo`); with none, the
 * path opens the Code home.
 */
export function SelectedRepoRedirect({ tab }: { tab: string }) {
  const t = useTranslations('code');
  const params = useParams();
  const search = useSearchParams();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const repoId = useCodeStore((s) => s.selectedRepoId);
  const defaultRepoChecked = useCodeStore((s) => s.defaultRepoCheckedFor === workspaceId);

  useEffect(() => {
    const target = selectedRepoTarget({ workspaceId, repoId, defaultRepoChecked, tab, query: search.toString() });
    if (target) router.replace(target);
  }, [workspaceId, repoId, defaultRepoChecked, router, search, tab]);

  return <Loading label={t('redirecting')} className="h-full" />;
}
