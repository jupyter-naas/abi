'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams, usePathname, useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { BookMarked, Code, Lock, Plus, Unlock } from 'lucide-react';
import { cn } from '@/lib/utils';
import { peekCodeRepos, readCodeRepos } from '@/lib/code-repos';
import { CollapsibleSection } from './collapsible-section';
import { getWorkspacePath } from './utils';

interface Repo {
  repo_id: string;
  name: string;
  private: boolean;
}

export function CodeSection({
  collapsed,
  detailOnly,
}: {
  collapsed: boolean;
  detailOnly?: boolean;
}) {
  const t = useTranslations('shell.sidebar.code');
  const tc = useTranslations('common');
  const router = useRouter();
  const pathname = usePathname();
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const codeBase = getWorkspacePath(workspaceId, '/code');
  // The repositories held for the workspace show at once; a fresh answer asks nothing.
  const [repos, setRepos] = useState<Repo[]>(() => peekCodeRepos<Repo>(workspaceId)?.data ?? []);
  /** The workspace the repositories shown belong to. */
  const listedFor = useRef(workspaceId);

  const fetchRepos = useCallback(async () => {
    if (!workspaceId) return;
    const held = peekCodeRepos<Repo>(workspaceId);
    if (held) {
      setRepos(held.data);
      listedFor.current = workspaceId;
      if (held.fresh) return;
    } else if (listedFor.current !== workspaceId) {
      // Another workspace's repositories are never shown while this one's are read.
      setRepos([]);
    }
    try {
      const res = await readCodeRepos(workspaceId);
      if (res.ok) {
        setRepos((await res.json()) as Repo[]);
        listedFor.current = workspaceId;
      }
    } catch {
      // ignore
    }
  }, [workspaceId]);

  useEffect(() => {
    void fetchRepos();
  }, [fetchRepos]);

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
      <div className="flex items-center justify-between px-1 pb-1">
        <button
          onClick={() => router.push(`${codeBase}/repos`)}
          className={cn(
            'flex items-center gap-1.5 rounded-md px-2 py-1 code-sidebar-list-row font-medium hover:bg-workspace-accent-10',
            pathname === `${codeBase}/repos` && 'text-workspace-accent',
          )}
        >
          <BookMarked size={13} />
          {t('allRepositories')}
        </button>
        <button
          onClick={() => router.push(`${codeBase}/new`)}
          title={t('newRepository')}
          aria-label={t('newRepository')}
          className="rounded p-0.5 text-muted-foreground transition-colors hover:bg-workspace-accent-10 hover:text-workspace-accent"
        >
          <Plus size={13} />
        </button>
      </div>

      <div className="space-y-0.5 px-1">
        <div className="px-2 py-1 text-micro font-medium uppercase tracking-wide text-muted-foreground">
          {t('repositories')}
        </div>
        {repos.length === 0 ? (
          <p className="px-2 py-1 text-xs text-muted-foreground">{t('noRepositories')}</p>
        ) : (
          repos.map((r) => {
            const href = `${codeBase}/r/${r.repo_id}`;
            const active = pathname.startsWith(href);
            return (
              <button
                key={r.repo_id}
                onClick={() => router.push(href)}
                className={cn(
                  'flex w-full items-center gap-1 rounded-md px-2 py-1 code-sidebar-list-row transition-colors hover:bg-workspace-accent-10',
                  active ? 'bg-workspace-accent-10 font-medium text-workspace-accent' : 'text-foreground',
                )}
              >
                {r.private ? (
                  <Lock size={11} className="flex-shrink-0 text-muted-foreground" />
                ) : (
                  <Unlock size={11} className="flex-shrink-0 text-muted-foreground" />
                )}
                <span className="truncate">{r.repo_id}</span>
              </button>
            );
          })
        )}
      </div>
    </CollapsibleSection>
  );
}
