'use client';

import { useEffect, useState } from 'react';
import { Activity, Eye, FileText } from 'lucide-react';
import { Card } from '@/components/analytics/card';
import { KpiCard } from '@/components/analytics/kpi-card';
import { CalendarPeriodControl } from '@/components/analytics/period-control';
import { EventIcon, formatEventName } from '@/components/analytics/event-icon';
import { formatDateTime } from '@/components/analytics/format';
import { EmptyBlock, LoadingBlock } from '@/components/analytics/states';
import { readAnalyticsJson } from '@/components/analytics/api';
import { useAuthHydrated } from '@/components/analytics/use-analytics';
import type { EventName } from '@/components/analytics/types';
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
  events: {
    event_id: string;
    event_name: EventName;
    page_path: string;
    workspace_name: string | null;
    timestamp: string;
  }[];
}

export default function UsagePage() {
  const [period, setPeriod] = useState<UsagePeriod>('this_week');
  const [timeZone, setTimeZone] = useState<string | null>(null);
  const authReady = useAuthHydrated();
  const userId = useAuthStore((s) => s.user?.id);
  const [retry, setRetry] = useState(0);
  const [result, setResult] = useState<{ key: string; data?: UsageResponse; error?: string } | null>(null);

  useEffect(() => {
    setTimeZone(Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
  }, []);

  const key = JSON.stringify([userId, timeZone, period, retry]);
  useEffect(() => {
    if (!authReady || !timeZone) return;
    const controller = new AbortController();
    const params = new URLSearchParams({ period, timezone: timeZone });
    authFetch(
      `${getApiUrl()}/api/auth/usage?${params}`,
      { signal: controller.signal, cache: 'no-store' },
      { settingsCache: false },
    )
      .then((response) => readAnalyticsJson<UsageResponse>(response))
      .then((data) => {
        if (!controller.signal.aborted) setResult({ key, data });
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setResult({ key, error: error instanceof Error ? error.message : 'Could not load usage.' });
        }
      });
    return () => controller.abort();
  }, [authReady, timeZone, period, key]);

  const current = result?.key === key ? result : null;
  const data = current?.data;
  const displayZone = data?.timezone ?? timeZone ?? 'UTC';
  return (
    <div className="space-y-6 text-foreground">
      <AccountPageHeader title="Usage" subtitle="Your activity across organizations and workspaces." />
      <CalendarPeriodControl value={period} onChange={setPeriod} timeZone={displayZone} periods={PERIODS} />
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
            subtitle={`${data.total_events.toLocaleString()} ${data.total_events === 1 ? 'event' : 'events'} in highlighted days · Last year of activity`}
          >
            <ActivityCalendar days={data.days} periodStart={data.period_start} />
            {data.days.every((day) => day.events === 0) && <EmptyBlock>No activity yet</EmptyBlock>}
          </Card>
          <Card title="Feed" subtitle="Your latest events">
            {data.events.length === 0 ? <EmptyBlock>No activity yet</EmptyBlock> : (
              <ul className="-mx-5 -my-5 divide-y divide-border/50">
                {data.events.map((event) => (
                  <li key={event.event_id} className="flex items-start gap-3 px-5 py-3 text-sm">
                    <EventIcon name={event.event_name} />
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                        <span className="font-medium text-foreground">{formatEventName(event.event_name)}</span>
                        {event.page_path && <span className="break-all text-xs text-muted-foreground">{event.page_path}</span>}
                      </div>
                      {event.workspace_name && <div className="mt-0.5 text-xs text-muted-foreground">{event.workspace_name}</div>}
                    </div>
                    <div className="shrink-0 text-right text-xs text-muted-foreground">{formatDateTime(event.timestamp, displayZone)}</div>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </>
      )}
    </div>
  );
}
