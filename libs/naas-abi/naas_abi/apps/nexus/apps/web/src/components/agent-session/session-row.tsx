'use client';

/**
 * One session in a list: its sign, its title, the agent of its task, what happens now, and since when.
 * The same row in the list of the workspace and in the tab of a repository, which adds the branch.
 */
import Link from 'next/link';
import { GitBranch } from 'lucide-react';
import { Ltr } from '@/components/ui/ltr';
import { StateSign, STATE_TEXT } from '@/components/ui/state-sign';
import { Since } from '@/components/work/since';
import { happeningOf, happensWords, sessionLabel, signOf } from '@/lib/agent-sessions/list-model';
import { settingsWords } from '@/lib/agent-sessions/settings';
import type { AgentProfile, AgentSession } from '@/lib/agent-sessions/types';
import { cn } from '@/lib/utils';
import './agent-session.css';

export function SessionRow({
  session,
  href,
  active = false,
  profiles,
  withBranch = false,
}: {
  session: AgentSession;
  href: string;
  active?: boolean;
  profiles?: Readonly<Record<string, AgentProfile>>;
  withBranch?: boolean;
}) {
  const sign = signOf(happeningOf(session));
  const title = sessionLabel(session, profiles);
  const works = settingsWords(session.settings ?? null);
  return (
    <Link
      href={href}
      aria-current={active ? 'page' : undefined}
      className={cn('agent-session-row', active && 'is-active')}
      title={[title, works].join('\n')}
      data-session-id={session.id}
      data-state={session.state}
      data-sign={sign}
    >
      <StateSign state={sign} hidden className="mt-0.5" />
      <span className="agent-session-row-text">
        <span className="agent-session-row-title own-direction" dir="auto">
          {title}
        </span>
        <span className="agent-session-row-line">
          <span className="agent-session-row-about">
            {session.started_for && (
              <>
                <span className="agent-session-row-agent">{session.started_for.agent}</span>
                <span aria-hidden="true">·</span>
              </>
            )}
            <span className={cn('agent-session-row-happens', sign === 'need' || sign === 'fail' ? STATE_TEXT[sign] : undefined)}>{happensWords(session)}</span>
          </span>
          <Since at={session.last_activity_at} className="agent-session-row-time" />
        </span>
        {withBranch && session.branch && (
          <span className="agent-session-row-branch">
            <GitBranch size={12} aria-hidden="true" />
            <Ltr>{session.branch}</Ltr>
          </span>
        )}
      </span>
    </Link>
  );
}
