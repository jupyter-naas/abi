'use client';

import type { SessionGroup } from '@/lib/agent-sessions/list-model';
import type { AgentProfile, AgentSession } from '@/lib/agent-sessions/types';
import { SessionRow } from './session-row';

/** The sessions of a list in their groups: Needs you, At work, Earlier. */
export function SessionGroups({
  groups,
  hrefOf,
  openId = null,
  profiles,
  withBranch,
}: {
  groups: readonly SessionGroup[];
  hrefOf: (session: AgentSession) => string;
  /** The session on the page now. */
  openId?: string | null;
  profiles?: Readonly<Record<string, AgentProfile>>;
  withBranch?: boolean;
}) {
  return (
    <>
      {groups.map((group) => (
        <section key={group.key} className="agent-session-group" aria-label={group.label} data-group={group.key}>
          <h2 className="agent-session-group-name">{group.label}</h2>
          <ul>
            {group.items.map((session) => (
              <li key={session.id}>
                <SessionRow session={session} href={hrefOf(session)} active={openId === session.id} profiles={profiles} withBranch={withBranch} />
              </li>
            ))}
          </ul>
        </section>
      ))}
    </>
  );
}
