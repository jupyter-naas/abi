'use client';

/**
 * What a session on a repository gives: its branch, and the pull request of that branch, or
 * "New pull request" with the form filled in. A branch that the start made is on the forge
 * once the agent has pushed it: until then the line says so. A merge may delete it: its pull
 * request stays. Read again each time the agent stops working. A forge that cannot be read
 * leaves the branch's name, with no link.
 */
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { GitBranch, GitPullRequest } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { buttonVariants } from '@/components/ui/button';
import { Ltr } from '@/components/ui/ltr';
import type { AgentSessionsApi } from '@/lib/agent-sessions/api';
import type { AgentSession, BranchItem, PullItem, RepoItem, SessionState } from '@/lib/agent-sessions/types';
import { codeRepoPath, newPullPath, repoPullPath } from '@/lib/code-routes';
import './agent-session.css';

export interface BranchResult {
  /** The branch is on the forge. */
  pushed: boolean;
  /** Its pull request: the open one, else the newest. */
  pull: PullItem | null;
  /** Where a new pull request goes; null when it would go to the branch itself. */
  target: string | null;
}

export function branchResult(
  session: Pick<AgentSession, 'branch' | 'cut_from'>,
  defaultBranch: string | undefined,
  branches: readonly BranchItem[],
  pulls: readonly PullItem[],
): BranchResult {
  const branch = session.branch || defaultBranch || '';
  const names = new Set(branches.map((b) => b.name));
  const own = pulls.filter((p) => p.source_branch === branch).sort((a, b) => b.number - a.number);
  const from = session.cut_from?.find((name) => names.has(name));
  const target = from ?? defaultBranch ?? null;
  return {
    pushed: names.has(branch),
    pull: own.find((p) => p.state === 'open') ?? own[0] ?? null,
    target: target === branch ? null : target,
  };
}

/** The states in which the agent does not work: what it pushed can be read. */
const AT_REST: readonly SessionState[] = ['idle', 'waiting', 'stopped', 'closed', 'failed'];

export function SessionBranch({
  session,
  state,
  api,
  title,
  readOnly = false,
}: {
  session: AgentSession;
  state: SessionState | null;
  api: AgentSessionsApi;
  /** The title a new pull request starts with. */
  title: string;
  /** No "New pull request": another person's session. */
  readOnly?: boolean;
}) {
  const t = useTranslations('agentSessions.branch');
  const [result, setResult] = useState<(BranchResult & { branch: string }) | null>(null);
  const { workspace_id: workspaceId, repository, branch: ownBranch, cut_from: cutFrom } = session;
  const atRest = state !== null && AT_REST.includes(state);
  const from = cutFrom?.join('\n') ?? '';

  useEffect(() => {
    // Read when the page opens, and each time the agent comes to rest.
    if (!repository || (!atRest && result !== null)) return;
    const controller = new AbortController();
    const { signal } = controller;
    void (async () => {
      try {
        const [repos, branches, pulls] = await Promise.all([
          api.repos(workspaceId, signal),
          api.branches(workspaceId, repository, signal),
          api.pulls(workspaceId, repository, signal),
        ]);
        if (signal.aborted) return;
        const main = repos.find((r: RepoItem) => r.repo_id === repository)?.default_branch;
        setResult({
          ...branchResult({ branch: ownBranch, cut_from: from ? from.split('\n') : [] }, main, branches, pulls),
          branch: ownBranch || main || '',
        });
      } catch {
        // The forge does not answer, or the person may not read it any more: the name stays.
      }
    })();
    return () => controller.abort();
    // `result` is only asked whether a first read was made.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, atRest, from, ownBranch, repository, workspaceId]);

  if (!repository) return null;
  const branch = result?.branch || ownBranch || '';
  if (!branch) return null;
  const pull = result?.pull ?? null;
  const canOpen = !readOnly && result?.pushed && result.target && pull?.state !== 'open';
  return (
    <section className="agent-session-fact agent-session-branch" data-testid="agent-session-branch">
      <h2>{t('title')}</h2>
      <p>
        <GitBranch size={14} aria-hidden="true" />
        {result?.pushed ? (
          <Link href={codeRepoPath(workspaceId, repository, branch)} className="agent-session-link" title={t('open')} data-testid="agent-session-branch-link">
            <Ltr>{branch}</Ltr>
          </Link>
        ) : (
          <span className="agent-session-branch-name">
            <Ltr>{branch}</Ltr>
          </span>
        )}
      </p>
      {result && !result.pushed && !pull && <p className="agent-session-note">{t('notPushed')}</p>}
      {pull && (
        <Link
          href={repoPullPath(workspaceId, repository, pull.number)}
          className="agent-session-link touch-target"
          data-testid="agent-session-pull-link"
          data-state={pull.state}
        >
          {t('pull', { number: String(pull.number), state: pull.state })}
        </Link>
      )}
      {canOpen && (
        <Link
          href={newPullPath(workspaceId, repository, { source: branch, target: result!.target, title })}
          className={buttonVariants({ variant: 'secondary', size: 'sm' })}
          data-testid="agent-session-new-pull"
        >
          <GitPullRequest size={14} aria-hidden="true" />
          {t('newPull')}
        </Link>
      )}
    </section>
  );
}
