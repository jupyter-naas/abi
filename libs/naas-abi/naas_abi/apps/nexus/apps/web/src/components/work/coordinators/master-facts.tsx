'use client';

/** The facts of the Master's session, beside its requests: its agent, its login, where it runs, what it used. */
import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Part, UsePart } from '@/components/agent-session/session-facts';
import { useLoginsOffered } from '@/hooks/use-logins-offered';
import { listLogins, ORGANISATION, type LoginList } from '@/lib/agent-logins';
import { loginText } from '@/lib/agent-sessions/credential';
import { askedSettings, effortWords, modelWords, UNKNOWN } from '@/lib/agent-sessions/settings';
import type { AgentSession } from '@/lib/agent-sessions/types';
import type { MasterState } from '@/lib/work/coordinators';
import type { RecipeOption } from '@/lib/work/types';
import { profileName } from './recipe-words';

/** What the session runs on, in words: a login's name comes from the person's own list. */
function useRunsOn(credential: string | null): string | null {
  const offered = useLoginsOffered();
  const [logins, setLogins] = useState<LoginList | null>(null);
  const own = credential !== null && credential !== ORGANISATION;
  useEffect(() => {
    if (!offered || !own) return;
    let live = true;
    // Cannot be read: the page says "one of your logins".
    listLogins().then(
      (list) => {
        if (live) setLogins(list);
      },
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [offered, own]);
  return loginText(credential, logins);
}

export function MasterFacts({
  master,
  session,
  profiles,
  providers,
  projectNames,
}: {
  master: MasterState;
  session: AgentSession | null;
  profiles: readonly RecipeOption[];
  providers?: Readonly<Record<string, string>>;
  projectNames: ReadonlyMap<number, string>;
}) {
  const t = useTranslations('work.coordinators.master');
  const tFacts = useTranslations('agentSessions.facts');
  const runsOn = useRunsOn(session?.credential ?? null);
  const profile = master.provider ? profileName(master.provider, profiles, providers) : t('defaultProfile');
  // Before its first session, and for a session that cannot be read: what its next start asks for.
  const settings = session?.settings ?? (master.provider ? askedSettings(profile, master.model, master.effort) : null);
  const { context_used: used, context_size: size, cost, currency } = session?.usage ?? {};
  const facts: [string, string | null][] = [
    [tFacts('program'), settings?.program ?? profile],
    [tFacts('model'), settings && modelWords(settings.model ?? UNKNOWN)],
    [tFacts('effort'), settings && effortWords(settings.effort ?? UNKNOWN)],
    [tFacts('runsOn'), runsOn],
    [t('project'), master.project_id === null ? null : projectNames.get(master.project_id) ?? t('projectNumber', { id: master.project_id })],
  ];
  return (
    <aside className="work-coordinators-facts agent-session-facts" aria-label={tFacts('agent')} data-testid="master-facts">
      <Part title={tFacts('agent')}>
        <dl>
          {facts.map(([name, value]) =>
            value ? (
              <div key={name} className="contents">
                <dt>{name}</dt>
                <dd className="own-direction" dir="auto">
                  {value}
                </dd>
              </div>
            ) : null,
          )}
        </dl>
      </Part>
      <UsePart
        context={used != null && size != null ? { used, size } : null}
        cost={cost != null ? { amount: cost, currency: currency ?? 'USD' } : null}
      />
    </aside>
  );
}
