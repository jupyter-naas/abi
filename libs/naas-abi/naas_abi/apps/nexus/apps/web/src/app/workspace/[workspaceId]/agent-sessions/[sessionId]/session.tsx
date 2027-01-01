'use client';

/**
 * /workspace/<id>/agent-sessions/<session>: one session, live. Its path is fixed: the
 * "Needs you" items of a wait link to it.
 */
import { useCallback, useMemo, useState } from 'react';
import { useParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { useRegisterShellTitle } from '@/components/shell/shell-title';
import { AgentSessionView } from '@/components/agent-session/agent-session-view';
import { useAgentSessionsList } from '@/components/agent-session/workspace-agent-sessions';
import { createAgentSessionsApi } from '@/lib/agent-sessions/api';
import { authFetch } from '@/stores/auth';
import type { AgentSession } from '@/lib/agent-sessions/types';
import { sessionLabel } from '@/lib/agent-sessions/list-model';
import { agentSessionsPath, decodeSegment, newAgentSessionPath } from '../lib/agent-sessions-route';
import '../agent-sessions.css';

export default function AgentSessionRoute() {
  const t = useTranslations('agentSessions.pages');
  const { workspaceId, sessionId } = useParams<{ workspaceId: string; sessionId: string }>();
  // With the list, which says who the reader is: on a phone no panel reads it beside this page.
  const shared = useAgentSessionsList();
  const fallbackApi = useMemo(() => createAgentSessionsApi(authFetch), []);
  const profiles = shared?.profiles;
  const noteSession = shared?.noteSession;
  const profileName = useCallback((id: string) => profiles?.[id]?.name, [profiles]);
  const hasTerminal = useCallback((id: string) => profiles?.[id]?.terminal, [profiles]);
  const [session, setSession] = useState<AgentSession | null>(null);
  const seen = useCallback(
    (read: AgentSession) => {
      setSession(read);
      noteSession?.(read);
    },
    [noteSession],
  );
  // The param can still hold an escape (`%2F`); a malformed one stays as it is.
  const id = decodeSegment(sessionId);
  // The phone's top bar has the title: the page does not say it again there.
  useRegisterShellTitle(session?.id === id ? sessionLabel(session, profiles) : t('session'));
  return (
    <div className="agent-sessions-page agent-sessions-page-session">
      <AgentSessionView
        key={id}
        sessionId={id}
        api={shared?.api ?? fallbackApi}
        profileName={profileName}
        hasTerminal={hasTerminal}
        listHref={agentSessionsPath(workspaceId)}
        newSessionHref={newAgentSessionPath(workspaceId)}
        titleInShell
        me={shared?.me}
        onSessionChange={seen}
      />
    </div>
  );
}
