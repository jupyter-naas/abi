'use client';

/**
 * Code in the sidebar: New repository, All repositories (the page), a search (it narrows this
 * list and the page alike, `useCodeStore`), then the workspace's repositories. A row opens its
 * repository.
 */
import { useMemo, type ReactNode } from 'react';
import Link from 'next/link';
import { useParams, usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Code, LayoutGrid, Lock, Search, Unlock } from 'lucide-react';
import { useText } from '@/i18n/message';
import { filterCodeRepos } from '@/lib/code-repos';
import { cn } from '@/lib/utils';
import { useCodeRepos, useCodeStore } from '@/stores/code';
import { CollapsibleSection } from './collapsible-section';
import { SidebarNewItem } from './sidebar-new-item';
import { getWorkspacePath } from './utils';

export function CodeSection({
  collapsed,
  detailOnly,
}: {
  collapsed: boolean;
  detailOnly?: boolean;
}) {
  const t = useTranslations('shell.sidebar.code');
  const tc = useTranslations('common');
  const text = useText();
  const router = useRouter();
  const pathname = usePathname();
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const codeBase = getWorkspacePath(workspaceId, '/code');
  const { repos, loading, error } = useCodeRepos(workspaceId, pathname);
  const query = useCodeStore((s) => s.searchQuery);
  const setSearchQuery = useCodeStore((s) => s.setSearchQuery);
  const shown = useMemo(() => filterCodeRepos(repos, query), [repos, query]);

  let body: ReactNode;
  if (shown.length > 0)
    body = shown.map((repo) => {
      const href = `${codeBase}/r/${repo.repo_id}`;
      const active = pathname === href || pathname.startsWith(`${href}/`);
      const Visibility = repo.private ? Lock : Unlock;
      return (
        <Link
          key={repo.repo_id}
          href={href}
          data-repo-row={repo.repo_id}
          aria-current={active ? 'page' : undefined}
          className={cn(
            'flex w-full items-center gap-1 rounded-md px-2 py-1 code-sidebar-list-row transition-colors hover:bg-workspace-accent-10',
            active && 'bg-workspace-accent-10',
          )}
        >
          <Visibility size={14} className="shrink-0 text-muted-foreground" aria-hidden="true" />
          <span className="truncate">{repo.repo_id}</span>
        </Link>
      );
    });
  else {
    const empty = repos.length > 0 ? t('noMatch') : loading ? t('loading') : error ? text(error) : t('noRepositories');
    body = <p className="px-2 py-1 text-xs text-muted-foreground">{empty}</p>;
  }

  return (
    <CollapsibleSection
      id="code"
      icon={<Code size={18} />}
      label={tc('code')}
      description={t('description')}
      href={getWorkspacePath(workspaceId, '/code/repos')}
      collapsed={collapsed}
      detailOnly={detailOnly}
    >
      <SidebarNewItem label={t('newRepository')} onClick={() => router.push(`${codeBase}/new`)} />
      <Link
        href={`${codeBase}/repos`}
        aria-current={pathname === `${codeBase}/repos` ? 'page' : undefined}
        className="shell-sidebar-home"
      >
        <LayoutGrid size={14} aria-hidden="true" />
        <span>{t('allRepositories')}</span>
      </Link>
      {repos.length > 0 && (
        <div className="px-2 pb-2 pt-2">
          <label className="relative block">
            <Search size={13} className="absolute left-2 top-2.5 text-muted-foreground" />
            <input
              aria-label={t('search')}
              placeholder={t('search')}
              value={query}
              onChange={(event) => setSearchQuery(event.target.value)}
              className="w-full rounded-md border bg-background py-2 pl-7 pr-2 text-xs"
            />
          </label>
        </div>
      )}
      <div className="shell-sidebar-home-gutter space-y-px">{body}</div>
    </CollapsibleSection>
  );
}
