'use client';

/**
 * /workspace/<id>/agent-sessions/<session>: one session, live. Its path is fixed: the
 * "Needs you" items of a wait link to it.
 */
import { useCallback, useMemo } from 'react';
import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useRegisterShellTitle } from '@/components/shell/shell-title';
import { AgentSessionView } from '@/components/agent-session/agent-session-view';
import { useWorkspaceAgentSessions } from '@/components/agent-session/workspace-agent-sessions';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import { authFetch } from '@/stores/auth';
import { agentSessionsPath, decodeSegment } from '../lib/agent-sessions-route';
import '../agent-sessions.css';

export default function AgentSessionRoute() {
  const t = useTranslations('agentSessions.pages');
  const { workspaceId, sessionId } = useParams<{ workspaceId: string; sessionId: string }>();
  const shared = useWorkspaceAgentSessions();
  const fallbackApi = useMemo(() => createAgentSessionsApi(authFetch), []);
  const profiles = shared?.profiles;
  const noteSession = shared?.noteSession;
  const profileName = useCallback((id: string) => profiles?.[id]?.name, [profiles]);
  const hasTerminal = useCallback((id: string) => profiles?.[id]?.terminal, [profiles]);
  useRegisterShellTitle(t('session'));
  // The param can still hold an escape (`%2F`); a malformed one stays as it is.
  const id = decodeSegment(sessionId);
  return (
    <div className="agent-sessions-page agent-sessions-page-session">
      <AgentSessionView
        key={id}
        sessionId={id}
        api={shared?.api ?? fallbackApi}
        profileName={profileName}
        hasTerminal={hasTerminal}
        listHref={agentSessionsPath(workspaceId)}
        onSessionChange={noteSession}
      />
    </div>
  );
}
