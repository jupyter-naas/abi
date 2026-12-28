'use client';

import { useEffect, useState } from 'react';
import { Activity, Eye, FileText } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import type { Formatter } from '@/i18n/format';
import { Card } from '@/components/analytics/card';
import { KpiCard } from '@/components/analytics/kpi-card';
import { CalendarPeriodControl } from '@/components/analytics/period-control';
import {
  ActivityFeedList,
  ActivityFilterBar,
  DEFAULT_ACTIVITY_SELECTION,
  ShowMore,
  activityParams,
  feedRows,
  type ActivitySelection,
} from '@/components/analytics/activity';
import { EmptyBlock, LoadingBlock } from '@/components/analytics/states';
import { AnalyticsHttpError, readAnalyticsJson } from '@/components/analytics/api';
import { useAuthHydrated } from '@/components/analytics/use-analytics';
import type { ActivityEvent, ActivityFacets, ActivityFeed, ActivityFilters } from '@/components/analytics/types';
import { LoadError } from '@/components/ui/notice';
import { getApiUrl } from '@/lib/config';
import { authFetch, useAuthStore } from '@/stores/auth';
import { AccountPageHeader } from '../components/account-page-header';
import { ActivityCalendar } from './activity-calendar';
import type { UsageDay } from './calendar';

/** The periods, in order; their names are `account.usage.periods.<id>` in the catalog. */
const PERIODS = ['this_week', 'this_month', 'this_year'] as const;
type UsagePeriod = (typeof PERIODS)[number];

interface UsageResponse {
  timezone: string;
  period_start: string;
  total_events: number;
  page_views: number;
  top_page: { path: string; title: string; views: number } | null;
  days: UsageDay[];
  filters: ActivityFilters;
  facets: ActivityFacets;
  feed: ActivityFeed;
  history_since: string | null;
}

function usageUrl(period: UsagePeriod, timeZone: string, selection: ActivitySelection, offset = 0): string {
  const params = new URLSearchParams({ period, timezone: timeZone, ...activityParams(selection) });
  if (offset) params.set('offset', String(offset));
  return `${getApiUrl()}/api/auth/usage?${params}`;
}

function readUsage(url: string, signal?: AbortSignal): Promise<UsageResponse> {
  return authFetch(url, { signal, cache: 'no-store' }, { settingsCache: false }).then((response) =>
    readAnalyticsJson<UsageResponse>(response),
  );
}

/** "since 18 December 2026" when the record starts within the calendar's year. */
function historyNote(format: Formatter, since: string | null, firstDay: string | undefined): Text | null {
  if (!since || !firstDay || since.slice(0, 10) <= firstDay) return null;
  const date = format.dateTime(new Date(since), { day: 'numeric', month: 'long', year: 'numeric' });
  return msg('account.usage.historyNote', { date });
}

export default function UsagePage() {
  const t = useTranslations('account.usage');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const periods = PERIODS.map((id) => ({ id, label: t(`periods.${id}`) }));
  const [period, setPeriod] = useState<UsagePeriod>('this_week');
  const [selection, setSelection] = useState<ActivitySelection>(DEFAULT_ACTIVITY_SELECTION);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const authReady = useAuthHydrated();
  const userId = useAuthStore((s) => s.user?.id);
  const [retry, setRetry] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: UsageResponse; error?: Text } | null>(null);
  const [more, setMore] = useState<{ key: string; events: ActivityEvent[]; loading: boolean }>({
    key: '',
    events: [],
    loading: false,
  });

  useEffect(() => {
    setTimeZone(Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
  }, []);

  const key = JSON.stringify([userId, timeZone, period, selection, retry]);
  useEffect(() => {
    if (!authReady || !timeZone) return;
    const controller = new AbortController();
    readUsage(usageUrl(period, timeZone, selection), controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setResult({ key, data });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setResult({
            key,
            error:
              error instanceof AnalyticsHttpError
                ? error.text
                : error instanceof Error
                  ? error.message
                  : msg('account.usage.loadFailed'),
          });
        }
      });
    return () => controller.abort();
  }, [authReady, timeZone, period, selection, key]);

  const current = result?.key === key ? result : null;
  // The last answer stays on screen while a filter or period change loads.
  const data = current?.data ?? (current?.error ? undefined : result?.data);
  const displayZone = data?.timezone ?? timeZone ?? 'UTC';
  const extra = more.key === key ? more.events : [];
  // The next page starts after every row read, repeated ones included.
  const read = data ? data.feed.events.length + extra.length : 0;
  const events = data ? feedRows([data.feed.events, extra]) : [];

  const showMore = () => {
    if (!data || !timeZone) return;
    setMore({ key, events: extra, loading: true });
    readUsage(usageUrl(period, timeZone, selection, read))
      .then((page) => setMore({ key, events: [...extra, ...page.feed.events], loading: false }))
      .catch(() => setMore({ key, events: extra, loading: false }));
  };

  const note = data ? historyNote(format, data.history_since, data.days[0]?.date) : null;
  return (
    <div className="space-y-6 text-foreground">
      <AccountPageHeader title={t('title')} subtitle={t('subtitle')} />
      <div className="space-y-3">
        <CalendarPeriodControl value={period} onChange={setPeriod} timeZone={displayZone} periods={periods} />
        <ActivityFilterBar facets={data?.facets ?? null} value={selection} onChange={setSelection} />
      </div>
      {current?.error ? (
        <LoadError onRetry={() => setRetry((n) => n + 1)}>{text(current.error)}</LoadError>
      ) : !data ? (
        <LoadingBlock label={t('loading')} />
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <KpiCard label={tc('events')} value={format.number(data.total_events)} icon={Activity} />
            <KpiCard label={t('pageViews')} value={format.number(data.page_views)} icon={Eye} />
            <KpiCard
              label={t('topPage')}
              value={data.top_page?.path ?? '—'}
              hint={data.top_page ? tc('viewCount', { count: data.top_page.views }) : undefined}
              icon={FileText}
              valueClassName="break-all text-lg"
            />
          </div>
          <Card
            title={tc('overview')}
            subtitle={t('overviewSubtitle', { count: data.total_events, note: note ? text(note) : '', hasNote: note ? 'true' : 'false' })}
          >
            <ActivityCalendar days={data.days} periodStart={data.period_start} />
            {data.days.every((day) => day.events === 0) && <EmptyBlock>{t('noActivityYet')}</EmptyBlock>}
          </Card>
          <Card title={t('feed')} subtitle={t('feedSubtitle')}>
            {events.length === 0 ? (
              <EmptyBlock>{t('noActivity')}</EmptyBlock>
            ) : (
              <>
                <ActivityFeedList events={events} timeZone={displayZone} />
                <ShowMore shown={read} total={data.feed.total} loading={more.loading} onMore={showMore} />
              </>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
