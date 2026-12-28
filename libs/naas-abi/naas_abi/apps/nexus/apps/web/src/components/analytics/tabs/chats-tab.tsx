'use client';

import { useCallback, useMemo, useState } from 'react';
import { Activity, Globe, Lock, MessageSquare, ThumbsDown, ThumbsUp, TrendingUp, Users } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { BarList, type BarItem } from '../bar-list';
import { Card } from '../card';
import { ConversationsTable } from '../conversations-table';
import { formatDateTime, formatNumber } from '../format';
import { KpiCard } from '../kpi-card';
import { LineChart } from '../line-chart';
import { EmptyBlock, ErrorBlock, LoadingBlock } from '../states';
import { useAnalytics } from '../use-analytics';
import { ChatDetailView } from './chat-detail';
import type { AnalyticsTabProps } from '../tabs';
import type { ChatAnalyticsResponse, UsersDirectoryEntry } from '../types';

/**
 * Chat figures and the conversations of the period. Without `ReadAnalyticsConversation`
 * (`canReadMessages` false) the list is metadata only: no message view, no copy/export.
 */
export function ChatsTab({
  scope,
  filters,
  timeZone,
  granularity,
  onUserPick,
  canReadMessages,
  directory,
}: AnalyticsTabProps & { canReadMessages: boolean; directory: UsersDirectoryEntry[] }) {
  const t = useTranslations('analytics.chats');
  const tc = useTranslations('analytics.common');
  const format = useFormatter();
  const { data, loading, error } = useAnalytics<ChatAnalyticsResponse>(scope, '/chat-analytics', filters);
  const [openId, setOpenId] = useState<string | null>(null);
  const [barFilter, setBarFilter] = useState<{ col: 'agents' | 'tools'; value: string } | null>(null);

  // The table knows emails only: a row's user is picked through the scope's directory.
  const userIdByEmail = useMemo(() => new Map(directory.map((u) => [u.user_email, u.user_id])), [directory]);
  const pickByEmail = useCallback(
    (email: string) => {
      const userId = userIdByEmail.get(email);
      if (userId) onUserPick(userId);
    },
    [userIdByEmail, onUserPick]
  );
  const canPickUser = useCallback((email: string) => userIdByEmail.has(email), [userIdByEmail]);
  const formatInZone = useCallback((iso: string) => formatDateTime(format, iso, timeZone), [format, timeZone]);

  function handleBarClick(col: 'agents' | 'tools', value: string) {
    setBarFilter((prev) => (prev?.col === col && prev.value === value ? null : { col, value }));
  }

  if (openId && canReadMessages) {
    return <ChatDetailView scope={scope} conversationId={openId} timeZone={timeZone} onClose={() => setOpenId(null)} />;
  }

  if (loading && !data) return <LoadingBlock />;
  if (error) return <ErrorBlock message={error} />;
  if (!data) return null;

  const k = data.kpi;
  const isEmpty = k.num_chats === 0;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
        <KpiCard label={t('chats')} value={formatNumber(format, k.num_chats)} icon={MessageSquare} />
        <KpiCard label={t('messages')} value={formatNumber(format, k.num_messages)} icon={Activity} />
        <KpiCard label={t('likes')} value={formatNumber(format, k.messages_liked)} icon={ThumbsUp} />
        <KpiCard label={t('dislikes')} value={formatNumber(format, k.messages_disliked)} icon={ThumbsDown} />
        <KpiCard label={t('agentsUsed')} value={format.number(k.agents_used)} icon={Users} />
        <KpiCard label={t('mostUsedAgent')} value={k.most_agent_used ?? '—'} icon={TrendingUp} />
        <KpiCard label={t('toolsUsed')} value={format.number(k.tools_used)} icon={Globe} />
        <KpiCard label={t('mostUsedTool')} value={k.most_tool_used ?? '—'} icon={TrendingUp} />
      </div>

      {isEmpty ? (
        <Card title={t('emptyTitle')}>
          <EmptyBlock>{tc('tryAnother')}</EmptyBlock>
        </Card>
      ) : (
        <>
          <div className="grid gap-6 lg:grid-cols-2">
            <Card title={t('chatsOverTime')} subtitle={t('chatsOverTimeHint', { granularity })}>
              <LineChart data={data.chats_over_time} granularity={granularity} unit="chats" />
            </Card>
            <Card title={t('messagesOverTime')} subtitle={t('messagesOverTimeHint', { granularity })}>
              <LineChart data={data.messages_over_time} granularity={granularity} unit="messages" />
            </Card>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card title={t('agentUsage')} subtitle={t('agentUsageHint')}>
              <div className="max-h-[200px] overflow-y-auto">
                <BarList
                  items={data.top_agents.map<BarItem>((a) => ({
                    key: a.agent,
                    label: a.agent,
                    sublabel: t('agentChats', { count: a.chats }),
                    value: a.messages,
                  }))}
                  valueLabel={(v) => t('messagesShort', { count: v })}
                  emptyText={t('noAgentData')}
                  activeKey={barFilter?.col === 'agents' ? barFilter.value : null}
                  onItemClick={(item) => handleBarClick('agents', item.key)}
                />
              </div>
            </Card>
            <Card title={t('toolUsage')} subtitle={t('toolUsageHint')}>
              <div className="max-h-[200px] overflow-y-auto">
                <BarList
                  items={data.top_tools.map<BarItem>((tool) => ({ key: tool.tool_name, label: tool.tool_name, value: tool.uses }))}
                  valueLabel={(v) => t('uses', { count: v })}
                  emptyText={t('noToolData')}
                  activeKey={barFilter?.col === 'tools' ? barFilter.value : null}
                  onItemClick={(item) => handleBarClick('tools', item.key)}
                />
              </div>
            </Card>
          </div>

          <Card
            title={t('conversations')}
            subtitle={t('conversationsHint', { count: data.top_chats.length, readable: canReadMessages ? 'true' : 'false' })}
            action={
              canReadMessages ? undefined : (
                <span
                  className="inline-flex items-center gap-1.5 text-xs text-muted-foreground"
                  title={t('metadataOnlyTitle')}
                >
                  <Lock size={12} aria-hidden />
                  {t('metadataOnly')}
                </span>
              )
            }
          >
            <ConversationsTable
              rows={data.top_chats}
              formatDateTime={formatInZone}
              onRowClick={canReadMessages ? (id) => setOpenId(id) : undefined}
              onUserClick={pickByEmail}
              canPickUser={canPickUser}
              externalFilter={barFilter ? { col: barFilter.col, values: [barFilter.value] } : null}
              onExternalFilterClear={() => setBarFilter(null)}
            />
          </Card>
        </>
      )}
    </div>
  );
}
