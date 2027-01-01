'use client';

/**
 * The stop of all agents, atop the Agents tab: whether agents may run, who stopped them and
 * why, and the one button that changes it. Shown to those who may read it (a platform
 * administrator), on an engine that runs agent sessions.
 */
import { useId, useMemo, useState } from 'react';
import { useTranslations } from 'next-intl';
import { dateTime, formatter } from '@/i18n/format';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import { isApiError } from '@/lib/agent-sessions/api';
import { createAgentsStopApi, type AgentsStop, type AgentsStopApi } from '@/lib/agent-sessions/stop';
import { authFetch } from '@/stores/auth';
import { usePoll } from '../use-poll';

const STOP_MS = 10_000;
const MAX_REASON = 500;

const words = (error: unknown) => (error instanceof Error ? error.message : String(error));

export function StopAllAgents({ api: injected, nonce = 0 }: { api?: AgentsStopApi; nonce?: number }) {
  const api = useMemo(() => injected ?? createAgentsStopApi(authFetch), [injected]);
  const t = useTranslations('settings.platform.system.agents.stopAll');
  const reasonId = useId();
  const [state, setState] = useState<AgentsStop | null>(null);
  const [unread, setUnread] = useState<string | null>(null);
  const [asking, setAsking] = useState<boolean | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  usePoll(
    async (signal) => {
      try {
        const read = await api.read(signal);
        if (signal.aborted) return;
        setState(read);
        setUnread(null);
      } catch (err) {
        if (signal.aborted) return;
        // Not theirs to read, or an engine with no agent sessions: nothing to show.
        const none = isApiError(err, 'not_found') || isApiError(err, 'forbidden');
        setUnread(none ? null : words(err));
        if (none) setState(null);
      }
    },
    STOP_MS,
    !busy,
    [api, nonce],
  );

  const ask = (stop: boolean) => {
    setReason('');
    setError(null);
    setAsking(stop);
  };
  const change = async () => {
    if (asking === null) return;
    setBusy(true);
    setError(null);
    try {
      const next = await api.change(asking, reason.trim());
      setState(next);
      setUnread(null);
      setAsking(null);
      toast({ tone: 'success', title: next.stopped ? t('didStop', { ended: next.ended }) : t('didAllow') });
    } catch (err) {
      setError(words(err));
    } finally {
      setBusy(false);
    }
  };

  if (!state && !unread) return null;
  const stopped = state?.stopped === true;
  return (
    <Card
      className="mx-6 my-3"
      title={t('title')}
      actions={
        // A stop is offered even when the state is not read: in an emergency, it is the safe one.
        stopped ? (
          <Button variant="secondary" size="sm" onClick={() => ask(false)} data-testid="agents-allow">
            {t('allow')}
          </Button>
        ) : (
          <Button variant="destructive" size="sm" onClick={() => ask(true)} data-testid="agents-stop-all">
            {t('stop')}
          </Button>
        )
      }
    >
      <div className="space-y-2 text-sm" data-testid="agents-stop-state" data-stopped={state ? String(stopped) : undefined}>
        {unread ? <Notice tone="warning">{t('unread', { reason: unread })}</Notice> : null}
        {state && stopped ? (
          <Notice tone="error">
            <p>{t('stopped')}</p>
            {state.at ? (
              <p>{t('since', { who: state.by_name || state.by || t('someone'), when: dateTime(formatter(), new Date(state.at)) })}</p>
            ) : null}
            {state.reason ? <p>{t('reasonGiven', { reason: state.reason })}</p> : null}
          </Notice>
        ) : null}
        {state && !stopped ? <p className="text-muted-foreground">{t('running')}</p> : null}
      </div>
      <ConfirmDialog
        open={asking !== null}
        title={asking ? t('stopTitle') : t('allowTitle')}
        description={asking ? t('stopBody') : t('allowBody')}
        confirmLabel={asking ? t('stop') : t('allow')}
        cancelLabel={t('keep')}
        destructive={asking === true}
        busy={busy}
        error={error}
        onConfirm={() => void change()}
        onCancel={() => setAsking(null)}
      >
        <Field label={t('reason')} hint={t('reasonHint')} htmlFor={reasonId}>
          <Input id={reasonId} value={reason} maxLength={MAX_REASON} onChange={(e) => setReason(e.target.value)} />
        </Field>
      </ConfirmDialog>
    </Card>
  );
}
