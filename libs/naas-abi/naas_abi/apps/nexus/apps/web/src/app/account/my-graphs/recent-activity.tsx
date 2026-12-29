'use client';

/** The last things the person did, from their own activity (Usage's), in the panel about them. */
import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useTranslations } from 'next-intl';
import { ActivityFeedList, DEFAULT_ACTIVITY_SELECTION } from '@/components/analytics/activity';
import { LoadError } from '@/components/ui/notice';
import { Loading } from '@/components/ui/spinner';
import { readUsage, usageUrl, type UsageResponse } from '../usage/read-usage';

const SHOWN = 5;

export function RecentActivity() {
  const t = useTranslations('account.myGraphs');
  const tu = useTranslations('account.usage');
  const [usage, setUsage] = useState<UsageResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
    setFailed(false);
    readUsage(usageUrl('last_year', timeZone, DEFAULT_ACTIVITY_SELECTION, { limit: SHOWN }), controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setUsage(data);
      })
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [attempt]);

  return (
    <section className="graph-workspace-section" aria-label={t('recentActivity')}>
      <h4>{t('recentActivity')}</h4>
      {failed ? (
        <LoadError onRetry={() => setAttempt((n) => n + 1)}>{tu('loadFailed')}</LoadError>
      ) : !usage ? (
        <Loading label={tu('loading')} />
      ) : usage.feed.events.length ? (
        <div className="-mx-3 p-5">
          <ActivityFeedList events={usage.feed.events} timeZone={usage.timezone} />
        </div>
      ) : (
        <p className="graph-browser-muted">{t('noActivity')}</p>
      )}
      <Link href="/account/usage" className="graph-link-row">
        {t('allActivity')}
      </Link>
    </section>
  );
}
