'use client';

/**
 * /workspace/<id>/agent-sessions: on a desktop, how many sessions need the person, and the way to
 * start one (the sidebar lists the sessions). On a phone the shell shows the list here instead
 * (`workspace-layout.tsx`, `AgentSessionsSection`).
 */
import { useParams, useRouter } from 'next/navigation';
import { Bot } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { EmptyState } from '@/components/ui/empty-state';
import { Button } from '@/components/ui/button';
import { NoSessionYet } from '@/components/agent-session/no-session-yet';
import { useAgentSessionsList } from '@/components/agent-session/workspace-agent-sessions';
import { useRegisterShellTitle } from '@/components/shell/shell-title';
import { newAgentSessionPath } from './lib/agent-sessions-route';
import './agent-sessions.css';

export default function AgentSessionsRoute() {
  const t = useTranslations('agentSessions.pages');
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const router = useRouter();
  useRegisterShellTitle(t('title'));
  const shared = useAgentSessionsList();
  const waiting = shared?.waiting ?? null;
  const start = (variant: 'primary' | 'secondary') => (
    <Button variant={variant} onClick={() => router.push(newAgentSessionPath(workspaceId))}>
      {t('new')}
    </Button>
  );
  return (
    <div className="agent-sessions-page agent-sessions-page-empty">
      {shared?.sessions?.length === 0 ? (
        <NoSessionYet action={start('primary')} />
      ) : (
        <EmptyState
          icon={<Bot size={28} strokeWidth={1.5} aria-hidden="true" />}
          title={waiting === null ? t('pick') : t('needYou', { count: parseInt(waiting, 10), shown: waiting })}
          description={t('pickHint')}
          action={start('secondary')}
        />
      )}
    </div>
  );
}
