'use client';

/** One agent session, under the tabs of its repository. */
import { useCallback, useMemo } from 'react';
import { AgentSessionView } from '@/components/agent-session/agent-session-view';
import { useAgentSessionsList } from '@/components/agent-session/workspace-agent-sessions';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import { newRepoSessionPath, repoSessionsPath } from '@/lib/code-routes';
import { authFetch } from '@/stores/auth';
import { useRepoParams } from '../use-repo-params';
import '../../../../../../agent-sessions/agent-sessions.css';

export default function RepoSessionPage() {
  const { workspaceId, repoId, sessionId } = useRepoParams();
  // With the list, which says who the reader is: in Code no panel reads it beside this page.
  const shared = useAgentSessionsList();
  const fallbackApi = useMemo(() => createAgentSessionsApi(authFetch), []);
  const profiles = shared?.profiles;
  const profileName = useCallback((id: string) => profiles?.[id]?.name, [profiles]);
  const hasTerminal = useCallback((id: string) => profiles?.[id]?.terminal, [profiles]);
  return (
    <div className="agent-sessions-page agent-sessions-page-session">
      <AgentSessionView
        key={sessionId}
        sessionId={sessionId}
        api={shared?.api ?? fallbackApi}
        profileName={profileName}
        hasTerminal={hasTerminal}
        listHref={repoSessionsPath(workspaceId, repoId)}
        newSessionHref={newRepoSessionPath(workspaceId, repoId)}
        me={shared?.me}
        onSessionChange={shared?.noteSession}
      />
    </div>
  );
}
