'use client';

/** A sent email as a reader shows it. HTML renders in a sandbox with no scripts. */
import { useTranslations } from 'next-intl';
import { useState } from 'react';
import { Tabs } from '@/components/ui/tabs';
import { absoluteTime } from '../data-model';

function list(value: string[] | string | undefined): string {
  if (!value) return '';
  return Array.isArray(value) ? value.join(', ') : value;
}

export function EmailView({
  from,
  to,
  cc,
  subject,
  text,
  html,
  sent_at,
}: {
  from?: string;
  to?: string[] | string;
  cc?: string[] | string;
  subject?: string;
  text?: string;
  html?: string;
  sent_at?: string;
}) {
  const t = useTranslations('settings.platform.system.data.viewers.email');
  const [mode, setMode] = useState<'html' | 'text'>(html ? 'html' : 'text');
  return (
    <article className="mail">
      <h3 className="mail-subject">{subject || t('noSubject')}</h3>
      <dl className="mail-headers">
        {from && (
          <>
            <dt>{t('from')}</dt>
            <dd>{from}</dd>
          </>
        )}
        <dt>{t('to')}</dt>
        <dd>{list(to) || '—'}</dd>
        {list(cc) && (
          <>
            <dt>{t('cc')}</dt>
            <dd>{list(cc)}</dd>
          </>
        )}
        {sent_at && (
          <>
            <dt>{t('sent')}</dt>
            <dd>{absoluteTime(sent_at)}</dd>
          </>
        )}
      </dl>
      {html && text && (
        <Tabs
          variant="segmented"
          label={t('bodyFormat')}
          className="w-fit"
          value={mode}
          onChange={setMode}
          items={[
            { id: 'html', label: t('html') },
            { id: 'text', label: t('text') },
          ]}
        />
      )}
      {mode === 'html' && html ? (
        <iframe className="mail-frame" title={t('body')} sandbox="" srcDoc={html} />
      ) : (
        <pre className="mail-text" dir="auto">{text || ''}</pre>
      )}
    </article>
  );
}
