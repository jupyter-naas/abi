'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { Avatar } from '../avatar';
import { Card } from '../card';
import { formatDateTime, formatDuration } from '../format';
import { scopeHasWorkspaces } from '../scope';
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../states';
import { useAnalytics } from '../use-analytics';
import type { AnalyticsTabProps } from '../tabs';
import type { SessionsResponse } from '../types';

const SHOWN = 200;

export function SessionsTab({ scope, filters, timeZone }: AnalyticsTabProps) {
  const t = useTranslations('analytics.sessions');
  const tc = useTranslations('common');
  const format = useFormatter();
  const { data, loading, error } = useAnalytics<SessionsResponse>(scope, '/sessions', filters);
  if (loading && !data) return <LoadingBlock />;
  if (error) return <ErrorBlock message={error} />;
  const sessions = data?.sessions ?? [];
  const workspaces = scopeHasWorkspaces(scope);
  return (
    <Card title={t('title')} subtitle={t('subtitle', { count: sessions.length })}>
      <div className="-mx-5 -my-5 overflow-x-auto">
        {sessions.length === 0 ? (
          <EmptyBlock>{t('noMatch')}</EmptyBlock>
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-border/60 text-left text-xs uppercase tracking-wide text-muted-foreground">
                <th className="px-5 py-3 font-medium">{tc('user')}</th>
                {workspaces && <th className="px-5 py-3 font-medium">{tc('workspace')}</th>}
                <th className="px-5 py-3 font-medium">{t('columns.started')}</th>
                <th className="px-5 py-3 text-right font-medium">{tc('duration')}</th>
                <th className="px-5 py-3 text-right font-medium">{t('columns.pageViews')}</th>
                <th className="px-5 py-3 text-right font-medium">{tc('events')}</th>
                <th className="px-5 py-3 font-medium">{t('columns.device')}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border/50">
              {sessions.slice(0, SHOWN).map((s) => (
                <tr key={s.session_id} className="transition-colors hover:bg-muted/40">
                  <td className="px-5 py-3">
                    <div className="flex items-center gap-2">
                      <Avatar email={s.user_email} size={22} />
                      <span className="truncate text-foreground">{s.user_email}</span>
                    </div>
                  </td>
                  {workspaces && (
                    <td className="px-5 py-3 text-muted-foreground">
                      {[s.workspace_name, s.organization_name].filter(Boolean).join(' · ') || '—'}
                    </td>
                  )}
                  <td className="px-5 py-3 text-muted-foreground">{formatDateTime(format, s.started_at, timeZone)}</td>
                  <td className="px-5 py-3 text-right tabular-nums">{formatDuration(format, s.duration_seconds)}</td>
                  <td className="px-5 py-3 text-right tabular-nums">{s.page_views}</td>
                  <td className="px-5 py-3 text-right tabular-nums">{s.events}</td>
                  <td className="px-5 py-3 text-muted-foreground">
                    {[s.device, s.browser].filter(Boolean).join(' · ') || '—'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {sessions.length > SHOWN && (
          <div className="border-t border-border/50 px-5 py-3 text-xs text-muted-foreground">
            {t('showingFirst', { shown: SHOWN, count: sessions.length })}
          </div>
        )}
      </div>
    </Card>
  );
}
