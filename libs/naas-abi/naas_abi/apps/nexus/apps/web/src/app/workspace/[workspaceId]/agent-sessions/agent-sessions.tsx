'use client';

/**
 * /workspace/<id>/agent-sessions: on a desktop, "pick a session or start one" (the sidebar
 * lists the sessions). On a phone the shell shows the list here instead
 * (`workspace-layout.tsx`, `AgentSessionsSection`).
 */
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { Bot } from 'lucide-react';
import { EmptyState } from '@/components/ui/empty-state';
import { buttonVariants } from '@/components/ui/button';
import { useRegisterShellTitle } from '@/components/shell/shell-title';
import { newAgentSessionPath } from './lib/agent-sessions-route';
import './agent-sessions.css';

export default function AgentSessionsRoute() {
  const { workspaceId } = useParams<{ workspaceId: string }>();
  useRegisterShellTitle('Agent sessions');
  return (
    <div className="agent-sessions-page agent-sessions-page-empty">
      <EmptyState
        icon={<Bot size={28} aria-hidden="true" />}
        title="Pick a session or start one"
        description="An agent works in a sandbox of its own. It asks you before it does what its profile does not allow."
        action={
          <Link href={newAgentSessionPath(workspaceId)} className={buttonVariants({ variant: 'primary' })}>
            New session
          </Link>
        }
      />
    </div>
  );
}
