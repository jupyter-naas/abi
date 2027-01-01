'use client';

/**
 * While the agent of a session starts: what happens, in order, and for how long it has run. The
 * sandbox and the clone are made by the first start only: a later one uses them again. A session
 * that runs directly on the person's machine has neither.
 */
import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { StateSign } from '@/components/ui/state-sign';
import './agent-session.css';

/** Longer than this, the page says that the start is slow. */
export const SLOW_START_SECONDS = 90;

export function SessionStarting({
  since,
  first,
  repository,
  direct = false,
}: {
  /** When this start began. */
  since: string | null;
  first: boolean;
  repository: boolean;
  direct?: boolean;
}) {
  const t = useTranslations('agentSessions.starting');
  // The page's own clock when the session's start is not known, or is ahead of it.
  const [opened] = useState(() => Date.now());
  const [now, setNow] = useState(opened);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const at = since ? Date.parse(since) : NaN;
  const seconds = Math.max(0, Math.floor((now - (Number.isNaN(at) || at > opened ? opened : at)) / 1000));
  return (
    <div className="agent-session-starting" data-testid="agent-session-starting">
      <p className="agent-session-starting-title" role="status">
        <StateSign state="run" hidden /> {t('title')}
      </p>
      <ol className="agent-session-starting-steps">
        {first && !direct && <li>{t('sandbox')}</li>}
        {first && repository && <li>{t('clone')}</li>}
        <li>{direct ? t(first ? 'agentDirect' : 'againDirect') : t(first ? 'agent' : 'again')}</li>
      </ol>
      <p className="agent-session-note">
        {t('elapsed', { seconds })} {seconds > SLOW_START_SECONDS ? t('slow') : t('usual')}
      </p>
    </div>
  );
}
