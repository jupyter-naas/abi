'use client';

import { useFormatter, useTranslations } from 'next-intl';
import { Badge } from '@/components/ui/badge';
import { Avatar } from '../avatar';
import { Card } from '../card';
import { formatRelative } from '../format';
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../states';
import { useAnalytics } from '../use-analytics';
import type { AnalyticsTabProps } from '../tabs';
import type { UsersResponse } from '../types';

export function UsersTab({ scope, filters, onUserPick }: AnalyticsTabProps) {
  const t = useTranslations('analytics.users');
  const tc = useTranslations('common');
  const format = useFormatter();
  const { data, loading, error } = useAnalytics<UsersResponse>(scope, '/users', filters);
  if (loading && !data) return <LoadingBlock />;
  if (error) return <ErrorBlock message={error} />;
  if (!data) return null;
  if (data.users.length === 0)
    return (
      <Card title={t('emptyTitle')}>
        <EmptyBlock>{t('emptyDescription')}</EmptyBlock>
      </Card>
    );
  return (
    <Card title={tc('users')} subtitle={t('subtitle')}>
      <div className="-mx-5 -my-5 overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border/60 text-left text-xs uppercase tracking-wide text-muted-foreground">
              <th className="px-5 py-3 font-medium">{tc('user')}</th>
              <th className="px-5 py-3 text-right font-medium">{t('columns.sessions')}</th>
              <th className="px-5 py-3 text-right font-medium">{t('columns.pageViews')}</th>
              <th className="px-5 py-3 text-right font-medium">{tc('workspaces')}</th>
              <th className="px-5 py-3 text-right font-medium">{tc('events')}</th>
              <th className="px-5 py-3 text-right font-medium">{tc('lastSeen')}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border/50">
            {data.users.map((u) => (
              <tr
                key={u.user_id}
                className="cursor-pointer transition-colors hover:bg-muted/40"
                onClick={() => onUserPick(u.user_id)}
              >
                <td className="px-5 py-3">
                  <div className="flex items-center gap-2.5">
                    <Avatar email={u.user_email} size={26} />
                    <span className="font-medium text-foreground">{u.user_email}</span>
                    {u.platform_admin && <Badge title={t('adminTitle')}>{t('admin')}</Badge>}
                  </div>
                </td>
                <td className="px-5 py-3 text-right tabular-nums">{u.sessions}</td>
                <td className="px-5 py-3 text-right tabular-nums">{u.page_views}</td>
                <td className="px-5 py-3 text-right tabular-nums">{u.workspaces}</td>
                <td className="px-5 py-3 text-right tabular-nums">{u.total_events}</td>
                <td className="px-5 py-3 text-right text-muted-foreground">{formatRelative(format, u.last_seen)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}
