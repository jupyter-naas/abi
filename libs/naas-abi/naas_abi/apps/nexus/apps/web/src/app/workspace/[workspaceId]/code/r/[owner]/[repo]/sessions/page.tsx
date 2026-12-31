'use client';

/** The Agent sessions tab of a repository: the person's sessions on it, all or of one branch. */
import { useEffect, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { GitBranch } from 'lucide-react';
import { buttonVariants } from '@/components/ui/button';
import { RepositorySessions } from '@/components/agent-session/repository-sessions';
import { StartSessionLink } from '@/components/agent-session/start-session-link';
import { useWorkspaceAgentSessions } from '@/components/agent-session/workspace-agent-sessions';
import { useFeature } from '@/hooks/use-feature';
import { ltrText } from '@/i18n/bidi';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import type { BranchItem } from '@/lib/agent-sessions/types';
import { repoSessionPath, repoSessionsPath } from '@/lib/code-routes';
import { authFetch, useAuthStore } from '@/stores/auth';
import { useRepoParams } from './use-repo-params';

export default function RepoSessionsPage() {
  const t = useTranslations('agentSessions.repository');
  const router = useRouter();
  const branch = useSearchParams()?.get('branch') ?? '';
  const { workspaceId, repoId } = useRepoParams();
  const offered = useFeature('agent_session');
  const shared = useWorkspaceAgentSessions();
  const fallbackApi = useMemo(() => createAgentSessionsApi(authFetch), []);
  const api = shared?.api ?? fallbackApi;
  const person = useAuthStore((s) => s.user?.name || s.user?.email) ?? t('you');
  const [branches, setBranches] = useState<BranchItem[]>([]);

  useEffect(() => {
    if (!offered) return;
    const controller = new AbortController();
    api.branches(workspaceId, repoId, controller.signal).then(
      (items) => {
        if (!controller.signal.aborted) setBranches(items);
      },
      () => undefined,
    );
    return () => controller.abort();
  }, [api, offered, workspaceId, repoId]);

  if (!offered) return <p className="p-6 text-sm text-muted-foreground">{t('notOffered')}</p>;

  const pick = (name: string) => {
    const tab = repoSessionsPath(workspaceId, repoId);
    router.replace(name ? `${tab}?branch=${encodeURIComponent(name)}` : tab);
  };
  const button = (
    <StartSessionLink workspaceId={workspaceId} repoId={repoId} branch={branch} className={buttonVariants({ size: 'sm' })} />
  );
  const names = branches.map((b) => b.name);
  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center gap-2 border-b border-border/50 px-4 py-2">
        <label className="flex min-w-0 items-center gap-1.5 border border-border px-2 py-1 text-xs">
          <GitBranch size={13} className="shrink-0 text-muted-foreground" aria-hidden="true" />
          <select
            aria-label={t('branch')}
            value={branch}
            onChange={(e) => pick(e.target.value)}
            className="min-w-0 max-w-52 bg-transparent outline-none"
            data-testid="repository-sessions-branch"
          >
            <option value="">{t('allBranches')}</option>
            {/* The branch of the address stays in the list when the forge has it no more. */}
            {(branch && !names.includes(branch) ? [branch, ...names] : names).map((name) => (
              <option key={name} value={name}>
                {ltrText(name)}
              </option>
            ))}
          </select>
        </label>
        <div className="ms-auto">{button}</div>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">
        <RepositorySessions
          workspaceId={workspaceId}
          repoId={repoId}
          branch={branch}
          api={api}
          profiles={shared?.profiles}
          person={person}
          sessionHref={(id) => repoSessionPath(workspaceId, repoId, id)}
          start={button}
        />
      </div>
    </div>
  );
}
