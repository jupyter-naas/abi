'use client';

/**
 * All repositories: the header every feature page has (Vectors, Datasets), then the workspace's
 * repositories, narrowed by the sidebar's search (`useCodeStore`).
 */
import { useMemo, type ReactNode } from 'react';
import Link from 'next/link';
import { useParams, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { BookMarked, GitBranch, Lock, Plus, Search, Unlock } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { Loading } from '@/components/ui/spinner';
import { useText } from '@/i18n/message';
import { filterCodeRepos } from '@/lib/code-repos';
import { useCodeRepos, useCodeStore } from '@/stores/code';
import { useTimeAgo } from '../r/[owner]/[repo]/pulls/_components/prkit';

export default function ReposIndexPage() {
  const t = useTranslations('code.repos');
  const tc = useTranslations('common');
  const text = useText();
  const timeAgo = useTimeAgo();
  const router = useRouter();
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const codeBase = `/workspace/${workspaceId}/code`;
  const { repos, loading, loaded, error } = useCodeRepos(workspaceId);
  const query = useCodeStore((s) => s.searchQuery);
  const shown = useMemo(() => filterCodeRepos(repos, query), [repos, query]);

  let body: ReactNode = null;
  if (loading) body = <Loading />;
  else if (repos.length === 0)
    body = error ? null : (
      <EmptyState framed icon={<BookMarked size={20} />} title={t('empty')} description={t('emptyHint')} />
    );
  else if (shown.length === 0) body = <EmptyState framed icon={<Search size={20} />} title={t('noMatch')} />;
  else
    body = (
      <ul className="divide-y divide-border/50 rounded-lg border border-border/60">
        {shown.map((r) => (
          <li key={r.repo_id} data-repo={r.repo_id} className="flex items-center gap-3 p-4">
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <Link
                  href={`${codeBase}/r/${r.repo_id}`}
                  className="truncate text-sm font-semibold text-workspace-accent hover:underline"
                >
                  {r.repo_id}
                </Link>
                <span className="flex items-center gap-1 rounded-full border border-border px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
                  {r.private ? <Lock size={9} /> : <Unlock size={9} />}
                  {r.private ? t('private') : t('public')}
                </span>
                {r.empty && (
                  <span className="rounded-full bg-amber-500/15 px-1.5 py-0.5 text-[10px] font-medium text-amber-600">
                    {t('emptyBadge')}
                  </span>
                )}
              </div>
              {r.description && (
                <p className="mt-0.5 truncate text-xs text-muted-foreground">{r.description}</p>
              )}
              <div className="mt-1 flex items-center gap-3 text-[11px] text-muted-foreground">
                {r.default_branch && (
                  <span className="flex items-center gap-1">
                    <GitBranch size={11} />
                    {r.default_branch}
                  </span>
                )}
                {r.updated_at && <span>{t('updated', { when: timeAgo(r.updated_at) })}</span>}
              </div>
            </div>
            <Link
              href={`${codeBase}/r/${r.repo_id}`}
              className="flex-shrink-0 rounded-md border border-border px-2.5 py-1.5 text-xs font-medium hover:bg-workspace-accent-10"
            >
              {tc('open')}
            </Link>
          </li>
        ))}
      </ul>
    );

  return (
    <div className="flex h-full flex-col gap-4 overflow-auto px-6 pb-8 pt-4">
      <PageHeader
        title={t('title')}
        badge={loaded ? t('badge', { count: repos.length }) : undefined}
        description={t('description')}
        actions={
          <Button size="sm" onClick={() => router.push(`${codeBase}/new`)} data-action="new-repository">
            <Plus size={14} aria-hidden="true" />
            {t('newRepository')}
          </Button>
        }
      />
      {error ? <Notice tone="error">{text(error)}</Notice> : null}
      {body}
    </div>
  );
}
