'use client';

import { useTranslations } from 'next-intl';
import { useState } from 'react';
import { authFetch } from '@/stores/auth';
import {
  ActivityFeedList,
  ActivityFilterBar,
  DEFAULT_ACTIVITY_SELECTION,
  ShowMore,
  activityParams,
  feedRows,
  type ActivitySelection,
} from '../activity';
import { readAnalyticsJson } from '../api';
import { Card } from '../card';
import { LineChart } from '../line-chart';
import { analyticsUrl } from '../scope';
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../states';
import { useAnalytics } from '../use-analytics';
import type { AnalyticsTabProps } from '../tabs';
import type { ActivityEvent, ScopedActivityResponse } from '../types';

/**
 * The scope's members' attributed EventService records (#2136): actions, navigation,
 * access checks and system effects, each a filter; the count, its series and the feed
 * read the same records.
 */
export function EventsTab({ scope, filters, timeZone, granularity }: AnalyticsTabProps) {
  const t = useTranslations('analytics.events');
  const [selection, setSelection] = useState<ActivitySelection>(DEFAULT_ACTIVITY_SELECTION);
  const extra = activityParams(selection);
  const { data, loading, error } = useAnalytics<ScopedActivityResponse>(scope, '/activity', filters, { extra });
  const key = analyticsUrl(scope, '/activity', filters, extra);
  const [more, setMore] = useState<{ key: string; events: ActivityEvent[]; loading: boolean }>({
    key: '',
    events: [],
    loading: false,
  });

  if (loading && !data) return <LoadingBlock />;
  if (error) return <ErrorBlock message={error} />;
  if (!data) return null;
  const loaded = more.key === key ? more.events : [];
  // The next page starts after every row read, repeated ones included.
  const read = data.feed.events.length + loaded.length;
  const events = feedRows([data.feed.events, loaded]);

  const showMore = () => {
    setMore({ key, events: loaded, loading: true });
    authFetch(analyticsUrl(scope, '/activity', filters, { ...extra, offset: String(read) }))
      .then((r) => readAnalyticsJson<ScopedActivityResponse>(r))
      .then((page) => setMore({ key, events: [...loaded, ...page.feed.events], loading: false }))
      .catch(() => setMore({ key, events: loaded, loading: false }));
  };

  return (
    <div className="space-y-6">
      <ActivityFilterBar facets={data.facets} value={selection} onChange={setSelection} />
      <Card
        title={t('overTime')}
        subtitle={t('matching', { count: data.total })}
      >
        <LineChart data={data.series} granularity={granularity} unit="events" />
      </Card>
      <Card title={t('stream')} subtitle={t('streamHint')}>
        {events.length === 0 ? (
          <EmptyBlock>{t('empty')}</EmptyBlock>
        ) : (
          <>
            <ActivityFeedList events={events} timeZone={timeZone} showPeople />
            <ShowMore shown={read} total={data.feed.total} loading={more.loading} onMore={showMore} />
          </>
        )}
      </Card>
    </div>
  );
}
