'use client';

/**
 * The agents that run now in a workspace, for its administrators: who, which profile, what it
 * does and since when, and a button that ends one. Never the session's title or its text: an
 * administrator ends a session of another person, and does not read it. Nothing when none runs,
 * and for anyone else (the API lists them none).
 */
import { useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { dateTime, formatter } from '@/i18n/format';
import { usePoll } from '@/app/settings/system/use-poll';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Notice } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import { isApiError } from '@/lib/agent-sessions/api';
import { createAgentsStopApi, ownerOf, type AgentsStopApi, type LiveAgent } from '@/lib/agent-sessions/stop';
import { authFetch } from '@/stores/auth';

const LIVE_MS = 10_000;

export function LiveAgents({
  workspaceId,
  api: injected,
  nonce = 0,
}: {
  workspaceId: string;
  api?: AgentsStopApi;
  nonce?: number;
}) {
  const api = useMemo(() => injected ?? createAgentsStopApi(authFetch), [injected]);
  const t = useTranslations('settings.workspace.agents.live');
  const [agents, setAgents] = useState<LiveAgent[]>([]);
  const [unread, setUnread] = useState(false);
  const [ending, setEnding] = useState<LiveAgent | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  usePoll(
    async (signal) => {
      try {
        const { items } = await api.live(workspaceId, signal);
        if (signal.aborted) return;
        setAgents(items);
        setUnread(false);
      } catch (err) {
        if (signal.aborted) return;
        // An engine with no agent sessions, or not theirs: nothing to show.
        const none = isApiError(err, 'not_found') || isApiError(err, 'forbidden');
        setUnread(!none);
        if (none) setAgents([]);
      }
    },
    LIVE_MS,
    Boolean(workspaceId) && !busy,
    [api, workspaceId, nonce],
  );

  const end = async () => {
    if (!ending) return;
    setBusy(true);
    setError(null);
    try {
      await api.end(workspaceId, ending.id).catch((err: unknown) => {
        // It ended in between: what was asked is so.
        if (!isApiError(err, 'not_found')) throw err;
      });
      toast({ tone: 'success', title: t('ended', { who: ownerOf(ending) }) });
      setAgents((shown) => shown.filter((agent) => agent.id !== ending.id));
      setEnding(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  if (!agents.length && !unread) return null;
  return (
    <Card title={t('title')} description={t('description')} flush>
      {unread ? (
        <div className="p-4">
          <Notice tone="warning">{t('unread')}</Notice>
        </div>
      ) : null}
      <ul className="divide-y divide-border" data-testid="live-agents">
        {agents.map((agent) => (
          <li key={agent.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-2 text-sm" data-live-agent={agent.id}>
            <span className="min-w-0 truncate font-medium text-foreground">{ownerOf(agent)}</span>
            <Badge variant="outline">{agent.profile_id}</Badge>
            <span className="text-muted-foreground">{t('state', { state: agent.state })}</span>
            {agent.task_id ? <span className="text-muted-foreground">{t('task', { task: agent.task_id })}</span> : null}
            <span className="text-xs text-muted-foreground">
              {t('since', { when: dateTime(formatter(), new Date(agent.created_at)) })}
            </span>
            <Button
              className="ms-auto"
              size="sm"
              variant="destructive-ghost"
              onClick={() => {
                setError(null);
                setEnding(agent);
              }}
            >
              {t('end')}
            </Button>
          </li>
        ))}
      </ul>
      <ConfirmDialog
        open={ending !== null}
        title={t('endTitle', { who: ending ? ownerOf(ending) : '' })}
        description={t('endBody')}
        confirmLabel={t('end')}
        cancelLabel={t('keep')}
        busy={busy}
        error={error}
        onConfirm={() => void end()}
        onCancel={() => setEnding(null)}
      />
    </Card>
  );
}
