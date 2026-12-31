'use client';

/**
 * "Start an agent session" on a page of Code: the start form of the repository, filled in with
 * the branch. Nothing shows where the person cannot start one: the workspace does not offer
 * agent sessions to them (`agent_session`), or none of its profiles is theirs to use.
 */
import Link from 'next/link';
import { Bot } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { useFeature } from '@/hooks/use-feature';
import { newRepoSessionPath } from '@/lib/code-routes';
import { useWorkspaceAgentSessions } from './workspace-agent-sessions';

/** Whether the person may start an agent session here, as far as the page knows; the API decides. */
export function useCanStartSession(): boolean {
  const offered = useFeature('agent_session');
  const profiles = Object.values(useWorkspaceAgentSessions()?.profiles ?? {});
  // Not read yet, or not readable: the form says what is missing.
  return offered && (profiles.length === 0 || profiles.some((p) => p.usable));
}

export function StartSessionLink({
  workspaceId,
  repoId,
  branch,
  className,
  iconSize = 13,
}: {
  workspaceId: string;
  repoId: string;
  branch?: string;
  className: string;
  iconSize?: number;
}) {
  const t = useTranslations('agentSessions.start');
  if (!useCanStartSession() || !workspaceId || !repoId) return null;
  return (
    <Link href={newRepoSessionPath(workspaceId, repoId, branch)} className={className} data-testid="start-agent-session">
      <Bot size={iconSize} aria-hidden="true" />
      {t('startSession')}
    </Link>
  );
}
