'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { BookMarked, GitBranch, Loader2, Lock, Plus, Search, Unlock } from 'lucide-react';
import { peekCodeRepos, readCodeRepos } from '@/lib/code-repos';
import { msg, UserError, useText, type Text } from '@/i18n/message';
import { failureText, useTimeAgo } from '../r/[owner]/[repo]/pulls/_components/prkit';

interface Repo {
  repo_id: string;
  name: string;
  default_branch: string;
  description: string;
  private: boolean;
  empty: boolean;
  updated_at: string | null;
}

export default function ReposIndexPage() {
  const t = useTranslations('code.repos');
  const tc = useTranslations('common');
  const text = useText();
  const timeAgo = useTimeAgo();
  const params = useParams();
  const workspaceId = typeof params?.workspaceId === 'string' ? params.workspaceId : '';
  const codeBase = `/workspace/${workspaceId}/code`;

  // The repositories held for the workspace show at once (no spinner); `refresh` reads them when old.
  const [repos, setRepos] = useState<Repo[]>(() => peekCodeRepos<Repo>(workspaceId)?.data ?? []);
  const [loading, setLoading] = useState(() => !peekCodeRepos(workspaceId));
  const [query, setQuery] = useState('');
  const [error, setError] = useState<Text | null>(null);

  const refresh = useCallback(async () => {
    const held = peekCodeRepos<Repo>(workspaceId);
    setRepos(held?.data ?? []);
    setLoading(!held);
    if (held?.fresh) return;
    try {
      const res = await readCodeRepos(workspaceId);
      if (!res.ok) throw new UserError(msg('code.repos.loadFailed', { status: res.status }));
      setRepos((await res.json()) as Repo[]);
    } catch (e) {
      setError(failureText(e));
    } finally {
      setLoading(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    if (workspaceId) void refresh();
  }, [workspaceId, refresh]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? repos.filter((r) => r.repo_id.toLowerCase().includes(q)) : repos;
  }, [repos, query]);

  return (
    <div className="flex h-full flex-col">
      <header className="flex h-14 flex-shrink-0 items-center gap-3 border-b border-border/50 px-4">
        <BookMarked size={18} className="text-workspace-accent" />
        <h1 className="text-sm font-medium">{t('title')}</h1>
        <Link
          href={`${codeBase}/new`}
          className="ml-auto flex items-center gap-1.5 rounded-md bg-workspace-accent px-2.5 py-1.5 text-xs font-medium text-white hover:opacity-90"
        >
          <Plus size={14} />
          {tc('new')}
        </Link>
      </header>

      {error && (
        <div className="border-b border-red-500/20 bg-red-500/10 px-4 py-2 text-xs text-red-600">
          {text(error)}
        </div>
      )}

      <div className="flex-1 overflow-auto p-6">
        <div className="mx-auto max-w-3xl space-y-4">
          <div className="relative">
            <Search
              size={15}
              className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground"
            />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={t('find')}
              className="w-full rounded-md border border-border bg-transparent py-2 pl-9 pr-3 text-sm outline-none focus:border-workspace-accent"
            />
          </div>

          {loading ? (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 size={16} className="animate-spin" />
              {tc('loading')}
            </div>
          ) : filtered.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {t.rich('empty', {
                link: (chunks) => (
                  <Link href={`${codeBase}/new`} className="text-workspace-accent hover:underline">
                    {chunks}
                  </Link>
                ),
              })}
            </p>
          ) : (
            <ul className="divide-y divide-border/50 rounded-lg border border-border/60">
              {filtered.map((r) => (
                <li key={r.repo_id} className="flex items-center gap-3 p-4">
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
                      <p className="mt-0.5 truncate text-xs text-muted-foreground">
                        {r.description}
                      </p>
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
          )}
        </div>
      </div>
    </div>
  );
}
