/** The signed-in person's own activity (`GET /api/auth/usage`): Usage, and My graphs' recent activity. */
import { readAnalyticsJson } from '@/components/analytics/api';
import { activityParams, type ActivitySelection } from '@/components/analytics/activity';
import type { ActivityFacets, ActivityFeed, ActivityFilters } from '@/components/analytics/types';
import { getApiUrl } from '@/lib/config';
import { authFetch } from '@/stores/auth';
import type { UsageDay } from './calendar';

/** The periods, in order; their names are `account.usage.periods.<id>` in the catalog. */
export const PERIODS = ['this_week', 'this_month', 'this_year'] as const;
/** `last_year` is the twelve months up to now, which the page's calendar shows. */
export type UsagePeriod = (typeof PERIODS)[number] | 'last_year';

export interface UsageResponse {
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

export function usageUrl(period: UsagePeriod, timeZone: string, selection: ActivitySelection, page: { offset?: number; limit?: number } = {}): string {
  const params = new URLSearchParams({ period, timezone: timeZone, ...activityParams(selection) });
  if (page.offset) params.set('offset', String(page.offset));
  if (page.limit) params.set('limit', String(page.limit));
  return `${getApiUrl()}/api/auth/usage?${params}`;
}

export function readUsage(url: string, signal?: AbortSignal): Promise<UsageResponse> {
  return authFetch(url, { signal, cache: 'no-store' }, { settingsCache: false }).then((response) =>
    readAnalyticsJson<UsageResponse>(response),
  );
}
