'use client';

import { useEffect, useState } from 'react';
import { GitPullRequestCreateArrow, Loader2 } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { toast } from '@/components/ui/toast';
import {
  githubLinkPath,
  publishShown,
  readGitHubLink,
  refusal,
  type GitHubLink,
  type GitHubPublication,
} from '@/lib/github-link';
import { authFetch } from '@/stores/auth';

/**
 * Publish (#2210), beside Clone on the workspace's own Code repository once it is linked to
 * GitHub (Settings › General): a review branch and a draft pull request of the module in the
 * linked folder; publishing again updates them. Nowhere else, and hidden without a link.
 */
export function PublishToGitHub({ workspaceId, repoId }: { workspaceId: string; repoId: string }) {
  const t = useTranslations('code.repo.publish');
  const [link, setLink] = useState<GitHubLink | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLink(null);
    if (workspaceId && repoId) {
      void readGitHubLink(workspaceId).then((next) => {
        if (!cancelled) setLink(next);
      });
    }
    return () => {
      cancelled = true;
    };
  }, [workspaceId, repoId]);

  if (!link || !publishShown(link, repoId)) return null;

  const publish = async () => {
    setBusy(true);
    try {
      const res = await authFetch(githubLinkPath(workspaceId, '/publish'), { method: 'POST' });
      if (!res.ok) {
        toast.error(t('failed'), (await refusal(res)) ?? undefined);
        return;
      }
      const done = (await res.json()) as GitHubPublication;
      const url = done.pull_request_url ?? done.url;
      toast({
        tone: 'success',
        title: t('done', { repo: link.repo ?? '' }),
        detail: done.pull_request_url ? undefined : t('branchOnly', { branch: done.branch }),
        action: url ? { label: t('open'), onClick: () => window.open(url, '_blank', 'noopener') } : undefined,
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <button
      type="button"
      onClick={() => void publish()}
      disabled={busy}
      title={t('hint', { repo: link.repo ?? '', folder: link.folder ?? '' })}
      className="flex items-center gap-1.5 rounded-md border border-border px-3 py-1 text-xs font-medium text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-50"
    >
      {busy ? <Loader2 size={13} className="animate-spin" /> : <GitPullRequestCreateArrow size={13} />}
      {t('button')}
    </button>
  );
}
