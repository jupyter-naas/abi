'use client';

import { Activity, Clock, Eye, Globe, Layers, Repeat, TrendingUp, Users } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { ltrText } from '@/i18n/bidi';
import { BarList, type BarItem } from '../bar-list';
import { Card } from '../card';
import { EventIcon, formatEventName } from '../event-icon';
import { formatDateTime, formatDuration, formatNumber } from '../format';
import { KpiCard } from '../kpi-card';
import { LineChart } from '../line-chart';
import { scopeHasWorkspaces } from '../scope';
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../states';
import { useAnalytics } from '../use-analytics';
import type { AnalyticsTabProps } from '../tabs';
import type { AnalyticsEvent, OverviewResponse } from '../types';

export function OverviewTab({ scope, filters, timeZone, granularity, onUserPick }: AnalyticsTabProps) {
  const t = useTranslations('analytics.overview');
  const tc = useTranslations('analytics.common');
  const tCommon = useTranslations('common');
  const format = useFormatter();
  const { data, loading, error } = useAnalytics<OverviewResponse>(scope, '/overview', filters);

  if (loading && !data) return <LoadingBlock />;
  if (error) return <ErrorBlock message={error} />;
  if (!data) return null;

  const k = data.kpi;
  const isEmpty = k.total_sessions === 0;
  const buckets = data.period?.granularity ?? granularity;
  const workspaces = scopeHasWorkspaces(scope);

  return (
    <div className="space-y-6">
      <div className={workspaces ? 'grid grid-cols-2 gap-4 md:grid-cols-4' : 'grid grid-cols-2 gap-4 md:grid-cols-3'}>
        <KpiCard label={t('activeUsers')} value={formatNumber(format, k.active_users)} icon={Users} />
        <KpiCard label={t('sessions')} value={formatNumber(format, k.total_sessions)} icon={Activity} />
        <KpiCard
          label={t('sessionsPerUser')}
          value={format.number(k.avg_sessions_per_user, { minimumFractionDigits: 1, maximumFractionDigits: 1 })}
          icon={Repeat}
        />
        <KpiCard label={t('pageViews')} value={formatNumber(format, k.total_page_views)} icon={Eye} />
        <KpiCard label={t('sessionDuration')} value={formatDuration(format, k.avg_session_duration_seconds)} icon={Clock} />
        <KpiCard label={t('returningUsers')} value={formatNumber(format, k.returning_users)} icon={TrendingUp} />
        {workspaces && (
          <>
            <KpiCard label={t('workspacesUsed')} value={formatNumber(format, k.workspaces_used)} icon={Layers} />
            <KpiCard
              label={t('mostActiveWorkspace')}
              value={k.most_active_workspace?.name ?? '—'}
              hint={
                k.most_active_workspace
                  ? withOrganization(
                      k.most_active_workspace.organization_name,
                      tc('events', { count: k.most_active_workspace.events })
                    )
                  : undefined
              }
              icon={Globe}
            />
          </>
        )}
      </div>

      {isEmpty ? (
        <Card title={t('emptyTitle')}>
          <EmptyBlock>{tc('tryAnother')}</EmptyBlock>
        </Card>
      ) : (
        <>
          <div className="grid gap-6 lg:grid-cols-2">
            <Card title={t('sessionsOverTime')} subtitle={t('sessionsOverTimeHint', { granularity: buckets })}>
              <LineChart data={data.sessions_over_time} granularity={buckets} unit="sessions" />
            </Card>
            <Card title={t('usersOverTime')} subtitle={t('usersOverTimeHint', { granularity: buckets })}>
              <LineChart data={data.active_users_over_time} granularity={buckets} unit="users" />
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card title={t('topUsers')} subtitle={t('topUsersHint')}>
              <BarList
                items={data.top_users.map<BarItem>((u) => ({
                  key: u.user_id,
                  label: u.platform_admin ? t('admin', { email: u.user_email }) : u.user_email,
                  sublabel: t('userSublabel', { sessions: u.sessions, views: u.page_views }),
                  value: u.total_events,
                }))}
                onItemClick={(item) => onUserPick(item.key)}
                valueLabel={(v) => tc('events', { count: v })}
              />
            </Card>
            <Card title={t('topPages')}>
              <BarList
                items={data.top_pages.map<BarItem>((p) => ({
                  key: p.page_path,
                  label: p.page_title,
                  sublabel: ltrText(p.page_path),
                  value: p.views,
                }))}
                valueLabel={(v) => tCommon('viewCount', { count: v })}
              />
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-5">
            {workspaces && (
              <div className="lg:col-span-2">
                <Card title={t('workspaceActivity')}>
                  <BarList
                    items={data.workspace_activity.map<BarItem>((w) => ({
                      key: w.workspace_id,
                      label: w.workspace_name,
                      sublabel: withOrganization(
                        w.organization_name,
                        t('workspaceSublabel', { users: w.active_users, sessions: w.sessions })
                      ),
                      value: w.events,
                    }))}
                    valueLabel={(v) => tc('events', { count: v })}
                  />
                </Card>
              </div>
            )}
            <div className={workspaces ? 'lg:col-span-3' : 'lg:col-span-5'}>
              <Card title={t('recentActivity')} subtitle={t('recentActivityHint')}>
                <RecentActivityList events={data.recent_activity} timeZone={timeZone} onUserPick={onUserPick} />
              </Card>
            </div>
          </div>
        </>
      )}
    </div>
  );
}

/** `text` after the workspace's organization, which only the platform's rows name. */
function withOrganization(organization: string | null | undefined, text: string): string {
  return organization ? `${organization} · ${text}` : text;
}

function RecentActivityList({
  events,
  timeZone,
  onUserPick,
}: {
  events: AnalyticsEvent[];
  timeZone: string;
  onUserPick: (userId: string) => void;
}) {
  const t = useTranslations('analytics.overview');
  const format = useFormatter();
  if (events.length === 0) return <EmptyBlock>{t('noRecentEvents')}</EmptyBlock>;
  const sorted = events.slice().sort((a, b) => b.timestamp.localeCompare(a.timestamp));
  return (
    <ul className="-mx-5 -my-5 divide-y divide-border/50">
      {sorted.map((e) => (
        <li key={e.event_id} className="flex items-start gap-3 px-5 py-2.5 text-sm">
          <EventIcon name={e.event_name} />
          <div className="min-w-0 flex-1">
            <div className="flex items-baseline gap-2">
              <span className="truncate font-medium text-foreground">{formatEventName(e.event_name)}</span>
              {e.page_path && <span dir="ltr" className="truncate text-xs text-muted-foreground">{e.page_path}</span>}
            </div>
            <div className="text-xs text-muted-foreground">
              {e.user_id ? (
                <button
                  type="button"
                  onClick={() => onUserPick(e.user_id as string)}
                  className="hover:text-foreground hover:underline"
                >
                  {e.user_email ?? e.user_id}
                </button>
              ) : (
                <span>{e.user_email ?? t('anonymous')}</span>
              )}
              {e.workspace_name && <span> · {e.workspace_name}</span>}
            </div>
          </div>
          <span className="flex-shrink-0 whitespace-nowrap text-xs text-muted-foreground">
            {formatDateTime(format, e.timestamp, timeZone)}
          </span>
        </li>
      ))}
    </ul>
  );
}
