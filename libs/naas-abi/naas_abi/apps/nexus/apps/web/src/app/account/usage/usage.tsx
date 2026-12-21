'use client';

import { useEffect, useState } from 'react';
import { Activity, Eye, FileText } from 'lucide-react';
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
import { readAnalyticsJson } from '@/components/analytics/api';
import { useAuthHydrated } from '@/components/analytics/use-analytics';
import type { ActivityEvent, ActivityFacets, ActivityFeed, ActivityFilters } from '@/components/analytics/types';
import { LoadError } from '@/components/ui/notice';
import { getApiUrl } from '@/lib/config';
import { authFetch, useAuthStore } from '@/stores/auth';
import { AccountPageHeader } from '../components/account-page-header';
import { ActivityCalendar } from './activity-calendar';
import type { UsageDay } from './calendar';

const PERIODS = [
  { id: 'this_week', label: 'This week' },
  { id: 'this_month', label: 'This month' },
  { id: 'this_year', label: 'This year' },
] as const;
type UsagePeriod = (typeof PERIODS)[number]['id'];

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
function historyNote(since: string | null, firstDay: string | undefined): string | null {
  if (!since || !firstDay || since.slice(0, 10) <= firstDay) return null;
  const date = new Date(since).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' });
  return `Activity recorded since ${date}`;
}

export default function UsagePage() {
  const [period, setPeriod] = useState<UsagePeriod>('this_week');
  const [selection, setSelection] = useState<ActivitySelection>(DEFAULT_ACTIVITY_SELECTION);
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const authReady = useAuthHydrated();
  const userId = useAuthStore((s) => s.user?.id);
  const [retry, setRetry] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: UsageResponse; error?: string } | null>(null);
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
          setResult({ key, error: error instanceof Error ? error.message : 'Could not load usage.' });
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

  const note = data ? historyNote(data.history_since, data.days[0]?.date) : null;
  return (
    <div className="space-y-6 text-foreground">
      <AccountPageHeader title="Usage" subtitle="Your activity across organizations and workspaces." />
      <div className="space-y-3">
        <CalendarPeriodControl value={period} onChange={setPeriod} timeZone={displayZone} periods={PERIODS} />
        <ActivityFilterBar facets={data?.facets ?? null} value={selection} onChange={setSelection} />
      </div>
      {current?.error ? (
        <LoadError onRetry={() => setRetry((n) => n + 1)}>{current.error}</LoadError>
      ) : !data ? (
        <LoadingBlock label="Loading usage" />
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
            <KpiCard label="Events" value={data.total_events.toLocaleString()} icon={Activity} />
            <KpiCard label="Page Views" value={data.page_views.toLocaleString()} icon={Eye} />
            <KpiCard
              label="Top Page"
              value={data.top_page?.path ?? '—'}
              hint={data.top_page ? `${data.top_page.views.toLocaleString()} views` : undefined}
              icon={FileText}
              valueClassName="break-all text-lg"
            />
          </div>
          <Card
            title="Overview"
            subtitle={`${data.total_events.toLocaleString()} ${data.total_events === 1 ? 'event' : 'events'} in highlighted days · Last year of activity${note ? ` · ${note}` : ''}`}
          >
            <ActivityCalendar days={data.days} periodStart={data.period_start} />
            {data.days.every((day) => day.events === 0) && <EmptyBlock>No activity yet</EmptyBlock>}
          </Card>
          <Card title="Feed" subtitle="Your events in the period, newest first">
            {events.length === 0 ? (
              <EmptyBlock>No activity in this period</EmptyBlock>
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
