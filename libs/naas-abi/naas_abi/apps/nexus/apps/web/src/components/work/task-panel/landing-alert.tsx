'use client';

/**
 * A landing that failed, at the top of the task on each tab: why, in the words of the forge or of git,
 * and the way on. When git refused the work, the next step is to send it back to its builder, with the
 * reason as a note; else it is to try again.
 */
import { useRef, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { Notice } from '@/components/ui/notice';
import { RequestCard } from '@/components/ui/request-card';
import { Spinner } from '@/components/ui/spinner';
import { buildColumn } from '@/lib/work/task-changes';
import { columnLabel } from '@/lib/work/task-panel';
import { may, type TaskLandingState } from '@/lib/work/types';
import type { PanelState } from './panel-state';
import { newId, type Read } from './use-changes';
import { useLandingActions } from './use-landing-actions';

export function LandingAlert({ panel, landing }: { panel: PanelState; landing: Read<TaskLandingState> }) {
  const t = useTranslations('work.landing');
  const { api, task, definition, allowed } = panel;
  const { buttons, busy, act, refused, dialog } = useLandingActions(panel, landing);
  const [sending, setSending] = useState(false);
  // One key for this failure: sent again after an error, it writes one note and moves the task once.
  const key = useRef<string | null>(null);
  const result = landing.value?.landing;
  if (result?.status !== 'failed') return null;

  const build = buildColumn(definition);
  const canSendBack = build !== null && build !== task.stage && may(allowed, 'MoveTask') && may(allowed, 'AddNote');
  const sendBack = async () => {
    if (sending) return;
    setSending(true);
    try {
      // The builder reads the notes of the task: the reason goes with it.
      key.current ??= newId();
      const body = t('failed.note', { reason: result.error ?? t('failed.noReason') });
      await api.sendBack(task.id, { body, comments: [], idempotency_key: key.current });
      // Sent: the next failure of this task is another round.
      key.current = null;
      landing.reload();
      panel.done();
    } catch (error) {
      panel.report(error, t('failed.notSentBack'));
    } finally {
      setSending(false);
    }
  };

  const off = busy !== null || sending;
  const back = canSendBack && (
    <Button key="back" size="sm" variant={result.git_refused ? 'primary' : 'secondary'} disabled={off} onClick={() => void sendBack()} data-testid="work-land-send-back">
      {sending && <Spinner size={12} />}
      {t('failed.sendBack', { column: columnLabel(definition, build) })}
    </Button>
  );
  const main = result.git_refused && canSendBack ? 'secondary' : 'primary';
  const again = (
    <>
      {buttons.retry && (
        <Button size="sm" variant={main} disabled={off} onClick={() => void act('retry')} data-testid="work-land-retry">
          {busy === 'retry' && <Spinner size={12} />}
          {t('failed.tryAgain')}
        </Button>
      )}
      {buttons.reopen && (
        <Button size="sm" variant={main} disabled={off} onClick={() => void act('reopen')} data-testid="work-land-reopen">
          {busy === 'reopen' && <Spinner size={12} />}
          {t('reopen')}
        </Button>
      )}
    </>
  );
  const any = canSendBack || buttons.retry || buttons.reopen || buttons.discard;
  return (
    <>
      <RequestCard
        tone="fail"
        data-testid="work-landing-failed"
        title={t('failed.title')}
        reason={result.error ? <span data-testid="work-landing-error">{result.error}</span> : t('failed.noReason')}
        actions={
          any ? (
            <>
              {result.git_refused ? back : again}
              {result.git_refused ? again : back}
              {buttons.discard && (
                <Button size="sm" variant="ghost" disabled={off} onClick={() => void act('discard')} data-testid="work-land-discard">
                  {busy === 'discard' && <Spinner size={12} />}
                  {t('failed.discard')}
                </Button>
              )}
            </>
          ) : undefined
        }
      >
        {refused && (
          <div data-testid="work-land-refused">
            <Notice tone="error">{refused}</Notice>
          </div>
        )}
      </RequestCard>
      {dialog}
    </>
  );
}
