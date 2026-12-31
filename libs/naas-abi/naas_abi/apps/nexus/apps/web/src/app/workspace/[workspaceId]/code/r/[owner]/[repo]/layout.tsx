'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useParams, usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { Bot, Code, GitBranch, GitPullRequest, Lock, Play, Unlock } from 'lucide-react';
import { useFeature } from '@/hooks/use-feature';
import { useIsMobile } from '@/hooks/use-is-mobile';
import { readCodeRepos } from '@/lib/code-repos';
import { repoSessionsBack } from '@/lib/code-routes';
import { ToolbarItems } from '@/components/ui/toolbar';
import { cn } from '@/lib/utils';
import { useCodeStore } from '@/stores/code';

type RepoTab = 'code' | 'sessions' | 'branches' | 'pulls' | 'actions';

export default function RepoLayout({ children }: { children: React.ReactNode }) {
  const t = useTranslations('code.repo');
  const params = useParams();
  const pathname = usePathname();
  const router = useRouter();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const owner = typeof params?.owner === 'string' ? params.owner : '';
  const repo = typeof params?.repo === 'string' ? params.repo : '';
  const repoId = owner && repo ? `${owner}/${repo}` : '';
  const repoBase = `/workspace/${workspaceId}/code/r/${repoId}`;
  const { setSelectedRepoId } = useCodeStore();
  const sessionsOffered = useFeature('agent_session');
  // A session on a phone owns the screen: its back button leads to the tab.
  const immersive = useIsMobile() && repoSessionsBack(pathname) !== null;
  const [meta, setMeta] = useState<{ private: boolean } | null>(null);

  // Make this repo the active selection so the reused tab views (branches /
  // pull requests) scope to it.
  useEffect(() => {
    if (repoId) setSelectedRepoId(repoId);
  }, [repoId, setSelectedRepoId]);

  useEffect(() => {
    if (!workspaceId || !repoId) return;
    void (async () => {
      try {
        // Live (a push changes a repository), shared with the page's read at the same time.
        const res = await readCodeRepos(workspaceId, { force: true });
        if (!res.ok) return;
        const repos = (await res.json()) as Array<{ repo_id: string; private: boolean }>;
        const found = repos.find((r) => r.repo_id === repoId);
        if (found) setMeta({ private: found.private });
      } catch {
        // ignore — header just omits the badge
      }
    })();
  }, [workspaceId, repoId]);

  const tabs: { id: RepoTab; key: string; icon: typeof Code }[] = [
    { id: 'code', key: '', icon: Code },
    ...(sessionsOffered ? [{ id: 'sessions' as const, key: '/sessions', icon: Bot }] : []),
    { id: 'branches', key: '/branches', icon: GitBranch },
    { id: 'pulls', key: '/pulls', icon: GitPullRequest },
    { id: 'actions', key: '/actions', icon: Play },
  ];

  return (
    <div className="flex h-full flex-col">
      <header className={cn('flex flex-shrink-0 flex-col gap-2 border-b border-border/50 px-4 pt-3', immersive && 'hidden')}>
        <div className="flex items-center gap-2">
          <Link
            href={`/workspace/${workspaceId}/code/repos`}
            className="text-sm text-muted-foreground hover:underline"
          >
            {t('repositories')}
          </Link>
          <span className="text-muted-foreground">/</span>
          <span className="text-sm font-semibold">{repoId}</span>
          {meta && (
            <span className="flex items-center gap-1 rounded-full border border-border px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground">
              {meta.private ? <Lock size={9} /> : <Unlock size={9} />}
              {meta.private ? t('private') : t('public')}
            </span>
          )}
        </div>
        {/* The tabs that do not fit fold into ⋯; the open one always stays. */}
        <nav className="-mb-px">
          <ToolbarItems
            label={t('moreTabs')}
            className="gap-1"
            items={tabs.map((tab) => {
              const href = `${repoBase}${tab.key}`;
              const active = tab.key === '' ? pathname === repoBase : pathname.startsWith(href);
              const Icon = tab.icon;
              const label = t(`tabs.${tab.id}`);
              return {
                id: tab.id,
                node: (
                  <Link
                    href={href}
                    className={cn(
                      'flex items-center gap-1.5 whitespace-nowrap border-b-2 px-3 py-2 text-sm font-medium transition-colors',
                      active
                        ? 'border-workspace-accent text-foreground'
                        : 'border-transparent text-muted-foreground hover:text-foreground',
                    )}
                  >
                    <Icon size={15} />
                    {label}
                  </Link>
                ),
                menu: active
                  ? undefined
                  : [{ id: tab.id, label, icon: <Icon size={14} />, onSelect: () => router.push(href) }],
              };
            })}
          />
        </nav>
      </header>
      <div className="min-h-0 flex-1">{children}</div>
    </div>
  );
}
