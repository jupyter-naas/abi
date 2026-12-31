'use client';

/**
 * The start form of a repository: `?branch=` and `?prompt=` fill it in. A link can come from
 * anywhere: the person reads the form, and nothing starts before they press Start.
 */
import { useMemo } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { PageHeader } from '@/components/ui/page-header';
import { StartSessionForm } from '@/components/agent-session/start-session-form';
import { useWorkspaceAgentSessions } from '@/components/agent-session/workspace-agent-sessions';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import { repoSessionPath } from '@/lib/code-routes';
import { authFetch } from '@/stores/auth';
import { agentSessionsPath } from '../../../../../../agent-sessions/lib/agent-sessions-route';
import { useRepoParams } from '../use-repo-params';
import '../../../../../../agent-sessions/agent-sessions.css';

export default function NewRepoSessionPage() {
  const t = useTranslations('agentSessions.pages');
  const router = useRouter();
  const search = useSearchParams();
  const { workspaceId, repoId } = useRepoParams();
  const shared = useWorkspaceAgentSessions();
  const fallbackApi = useMemo(() => createAgentSessionsApi(authFetch), []);
  const branch = search?.get('branch') ?? '';
  const prompt = search?.get('prompt') ?? '';
  return (
    <div className="agent-sessions-page agent-sessions-page-form">
      <PageHeader title={t('newAgentSession')} description={t('newHint')} />
      <StartSessionForm
        // Another link to this page fills the form in again.
        key={`${repoId}\n${branch}\n${prompt}`}
        workspaceId={workspaceId}
        api={shared?.api ?? fallbackApi}
        initial={{ repository: repoId, branch, prompt }}
        listHref={agentSessionsPath(workspaceId)}
        onStarted={(session) => {
          shared?.noteSession(session);
          router.push(repoSessionPath(workspaceId, repoId, session.id));
        }}
      />
    </div>
  );
}
