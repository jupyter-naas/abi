import { useTranslations } from 'next-intl';

/** What a field cut by the service (`truncated: true`) shows. */
export function CutNote() {
  const t = useTranslations('agentSessions');
  return <p className="agent-session-cut">{t('cut')}</p>;
}
