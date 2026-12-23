'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { Ltr } from '@/components/ui/ltr';
import { ltrText } from '@/i18n/bidi';
import { useText } from '@/i18n/message';
import { useState } from 'react';
import { Activity, Clock, Eye, FileText, Layers, Repeat } from 'lucide-react';
import { cn } from '@/lib/utils';
import { BarList } from '../bar-list';
import { Card } from '../card';
import { EventIcon, formatEventName } from '../event-icon';
import { formatDateTime, formatDuration, formatRelative, formatTime, workspaceLabel } from '../format';
import { KpiCard } from '../kpi-card';
import { scopeHasWorkspaces } from '../scope';
import { EmptyBlock, LoadingBlock } from '../states';
import { useAnalytics } from '../use-analytics';
import type { AnalyticsTabProps } from '../tabs';
import type { AnalyticsEvent, UserDetail } from '../types';

const HISTORY_SHOWN = 100;

/** One member's activity in the period (`GET {base}/analytics/users/{user_id}`). */
export function UserDetailTab({
  scope,
  filters,
  timeZone,
  onClear,
}: AnalyticsTabProps & { onClear: () => void }) {
  const { data, loading, error, status } = useAnalytics<UserDetail>(
    scope,
    `/users/${encodeURIComponent(filters.userId)}`,
    filters
  );
  const t = useTranslations('analytics.userDetail');
  const tCommon = useTranslations('common');
  const tc = useTranslations('analytics.common');
  const text = useText();
  const format = useFormatter();
  const [expandedSession, setExpandedSession] = useState<string | null>(null);

  if (loading && !data) return <LoadingBlock />;
  if (error)
    return (
      <Card
        title={t('failed')}
        action={
          <button type="button" onClick={onClear} className="text-xs text-primary hover:underline">
            {t('clearFilter')}
          </button>
        }
      >
        <EmptyBlock>{status === 404 ? t('notInScope') : text(error)}</EmptyBlock>
      </Card>
    );
  if (!data) return null;

  const eventsBySession = new Map<string, AnalyticsEvent[]>();
  for (const e of data.events) {
    const list = eventsBySession.get(e.session_id) ?? [];
    list.push(e);
    eventsBySession.set(e.session_id, list);
  }
  const workspaces = scopeHasWorkspaces(scope);

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-4 md:grid-cols-3">
        <KpiCard
          label={t('firstSeen')}
          value={formatRelative(format, data.first_seen)}
          hint={formatDateTime(format, data.first_seen, timeZone)}
          icon={Clock}
        />
        <KpiCard
          label={tCommon('lastSeen')}
          value={formatRelative(format, data.last_seen)}
          hint={formatDateTime(format, data.last_seen, timeZone)}
          icon={Activity}
        />
        <KpiCard label={t('sessions')} value={format.number(data.total_sessions)} icon={Repeat} />
        <KpiCard label={t('pageViews')} value={format.number(data.total_page_views)} icon={Eye} />
        <KpiCard
          label={t('mostVisitedPage')}
          value={data.most_visited_page?.title ?? '—'}
          hint={data.most_visited_page ? tCommon('viewCount', { count: data.most_visited_page.views }) : undefined}
          icon={FileText}
        />
        <KpiCard
          label={t('workspacesUsed')}
          value={format.number(data.workspaces_used.length)}
          hint={data.workspaces_used.map((w) => w.name).join(', ') || undefined}
          icon={Layers}
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-5">
        <div className="space-y-6 lg:col-span-2">
          <Card title={t('pagesVisited')}>
            <BarList
              items={data.pages.map((p) => ({
                key: p.page_path,
                label: p.page_title,
                sublabel: ltrText(p.page_path),
                value: p.views,
              }))}
              valueLabel={(v) => tCommon('viewCount', { count: v })}
              emptyText={t('noPages')}
            />
          </Card>
          {workspaces && (
            <Card title={t('workspacesUsed')}>
              {data.workspaces_used.length === 0 ? (
                <EmptyBlock>{t('noWorkspaces')}</EmptyBlock>
              ) : (
                <ul className="space-y-1.5">
                  {data.workspaces_used.map((w) => (
                    <li key={w.id} className="flex items-center gap-2 border border-border/60 px-3 py-2 text-sm">
                      <Layers size={13} className="text-primary" />
                      <span className="font-medium text-foreground">{w.name}</span>
                      <span dir="ltr" className="ms-auto truncate text-xs text-muted-foreground">{w.id}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          )}
        </div>

        <div className="lg:col-span-3">
          <Card title={t('sessionTimeline')} subtitle={t('sessionTimelineHint')}>
            {data.sessions.length === 0 ? (
              <EmptyBlock>{t('noSessions')}</EmptyBlock>
            ) : (
              <ul className="-mx-5 -my-5 divide-y divide-border/50">
                {data.sessions.map((s) => {
                  const expanded = expandedSession === s.session_id;
                  const events = eventsBySession.get(s.session_id) ?? [];
                  return (
                    <li key={s.session_id}>
                      <button
                        type="button"
                        aria-expanded={expanded}
                        onClick={() => setExpandedSession(expanded ? null : s.session_id)}
                        className={cn(
                          'flex w-full items-center gap-3 px-5 py-3 text-start text-sm transition-colors hover:bg-muted/40',
                          expanded && 'bg-muted/40'
                        )}
                      >
                        <span className="flex h-7 w-7 flex-shrink-0 items-center justify-center rounded-full bg-primary/10 text-xs font-semibold tabular-nums text-primary">
                          {s.events}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="font-medium text-foreground">{formatDateTime(format, s.started_at, timeZone)}</div>
                          <div className="text-xs text-muted-foreground">
                            {workspaces && `${workspaceLabel(s)} · `}
                            {formatDuration(format, s.duration_seconds)} · {t('pageViewsCount', { count: s.page_views })}
                          </div>
                        </div>
                        <span className="text-xs text-muted-foreground">
                          {[s.device, s.browser].filter(Boolean).join(' · ')}
                        </span>
                      </button>
                      {expanded && (
                        <ul className="bg-muted/20 py-2">
                          {events.length === 0 ? (
                            <li className="px-5 py-2 text-xs text-muted-foreground">{t('noSessionEvents')}</li>
                          ) : (
                            events
                              .slice()
                              .sort((a, b) => a.timestamp.localeCompare(b.timestamp))
                              .map((e) => (
                                <li key={e.event_id} className="flex items-center gap-3 px-5 py-1.5 text-xs">
                                  <EventIcon name={e.event_name} size={11} />
                                  <span className="font-medium text-foreground">{formatEventName(e.event_name)}</span>
                                  {e.page_path && <span dir="ltr" className="truncate text-muted-foreground">{e.page_path}</span>}
                                  <span className="ms-auto text-muted-foreground">{formatTime(format, e.timestamp, timeZone)}</span>
                                </li>
                              ))
                          )}
                        </ul>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </Card>
        </div>
      </div>

      <Card title={t('eventHistory')} subtitle={tc('events', { count: data.events.length })}>
        <ul className="-mx-5 -my-5 divide-y divide-border/50">
          {data.events.slice(0, HISTORY_SHOWN).map((e) => (
            <li key={e.event_id} className="flex items-start gap-3 px-5 py-2.5 text-sm">
              <EventIcon name={e.event_name} />
              <div className="min-w-0 flex-1">
                <div className="font-medium text-foreground">{formatEventName(e.event_name)}</div>
                <div className="text-xs text-muted-foreground">
                  {e.page_path && <Ltr>{e.page_path}</Ltr>} {workspaces && e.workspace_name ? `· ${e.workspace_name}` : ''}
                </div>
              </div>
              <span className="whitespace-nowrap text-xs text-muted-foreground">{formatDateTime(format, e.timestamp, timeZone)}</span>
            </li>
          ))}
        </ul>
        {data.events.length > HISTORY_SHOWN && (
          <div className="mt-3 text-center text-xs text-muted-foreground">
            {t('showingFirst', { shown: HISTORY_SHOWN, count: data.events.length })}
          </div>
        )}
      </Card>
    </div>
  );
}
