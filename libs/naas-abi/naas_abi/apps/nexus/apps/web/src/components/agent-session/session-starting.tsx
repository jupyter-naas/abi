'use client';

/** While the agent of a new session starts: what happens, in order, and for how long it has run. */
import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Spinner } from '@/components/ui/spinner';
import './agent-session.css';

/** Longer than this, the page says that the start is slow. */
export const SLOW_START_SECONDS = 90;

export function SessionStarting({ since, repository }: { since: string | null; repository: boolean }) {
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
        <Spinner size={14} /> {t('title')}
      </p>
      <ol className="agent-session-starting-steps">
        <li>{t('sandbox')}</li>
        {repository && <li>{t('clone')}</li>}
        <li>{t('agent')}</li>
      </ol>
      <p className="agent-session-note">
        {t('elapsed', { seconds })} {seconds > SLOW_START_SECONDS ? t('slow') : t('usual')}
      </p>
    </div>
  );
}
