'use client';

/**
 * /workspace/<id>/agent-sessions: on a desktop, "pick a session or start one" (the sidebar
 * lists the sessions). On a phone the shell shows the list here instead
 * (`workspace-layout.tsx`, `AgentSessionsSection`).
 */
import { useParams, useRouter } from 'next/navigation';
import { Bot } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { EmptyState } from '@/components/ui/empty-state';
import { Button } from '@/components/ui/button';
import { useRegisterShellTitle } from '@/components/shell/shell-title';
import { newAgentSessionPath } from './lib/agent-sessions-route';
import './agent-sessions.css';

export default function AgentSessionsRoute() {
  const t = useTranslations('agentSessions.pages');
  const { workspaceId } = useParams<{ workspaceId: string }>();
  const router = useRouter();
  useRegisterShellTitle(t('title'));
  return (
    <div className="agent-sessions-page agent-sessions-page-empty">
      <EmptyState
        icon={<Bot size={28} aria-hidden="true" />}
        title={t('pick')}
        description={t('pickHint')}
        action={
          <Button onClick={() => router.push(newAgentSessionPath(workspaceId))}>{t('new')}</Button>
        }
      />
    </div>
  );
}
