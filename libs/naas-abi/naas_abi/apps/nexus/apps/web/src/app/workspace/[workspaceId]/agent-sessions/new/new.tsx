'use client';

/** /workspace/<id>/agent-sessions/new: the start form. */
import { useMemo } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { PageHeader } from '@/components/ui/page-header';
import { useRegisterShellTitle } from '@/components/shell/shell-title';
import { StartSessionForm } from '@/components/agent-session/start-session-form';
import { useWorkspaceAgentSessions } from '@/components/agent-session/workspace-agent-sessions';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import { authFetch } from '@/stores/auth';
import { agentSessionPath } from '../lib/agent-sessions-route';
import '../agent-sessions.css';

export default function NewAgentSessionRoute() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const router = useRouter();
  const shared = useWorkspaceAgentSessions();
  const fallbackApi = useMemo(() => createAgentSessionsApi(authFetch), []);
  useRegisterShellTitle('New session');
  return (
    <div className="agent-sessions-page agent-sessions-page-form">
      <PageHeader title="New agent session" description="The agent starts in a sandbox of its own, with the profile you pick." />
      <StartSessionForm
        workspaceId={workspaceId}
        api={shared?.api ?? fallbackApi}
        onStarted={(session) => {
          shared?.noteSession(session);
          router.push(agentSessionPath(workspaceId, session.id));
        }}
      />
    </div>
  );
}
