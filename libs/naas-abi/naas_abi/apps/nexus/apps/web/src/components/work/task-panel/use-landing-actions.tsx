'use client';

/**
 * What a person can do about a task's landing (`landingButtons`): land it, land it again, open its
 * pull request again, or discard its work (after a confirmation). An action that the work service
 * refuses keeps its reason (`refused`) until the next click, or until the landing goes on: a toast alone
 * fades before it is read.
 */
import { useEffect, useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { msg, translate, type Message } from '@/i18n/message';
import { useConfirm } from '@/components/ui/dialogs';
import { toast } from '@/components/ui/toast';
import { errorMessage } from '@/lib/work/api';
import { landingButtons, type LandingButtons } from '@/lib/work/landing';
import type { TaskLandingState } from '@/lib/work/types';
import type { PanelState } from './panel-state';
import type { Read } from './use-changes';

export type LandingAction = 'land' | 'retry' | 'reopen' | 'discard' | 'openAgain';

const STARTED: Record<LandingAction, Message> = {
  land: msg('work.landing.started.land'),
  retry: msg('work.landing.started.retry'),
  reopen: msg('work.landing.started.reopen'),
  discard: msg('work.landing.started.discard'),
  openAgain: msg('work.landing.started.openAgain'),
};

const REFUSED: Record<LandingAction, Message> = {
  land: msg('work.landing.refused.land'),
  retry: msg('work.landing.refused.land'),
  reopen: msg('work.landing.refused.reopen'),
  discard: msg('work.landing.refused.discard'),
  openAgain: msg('work.landing.refused.openAgain'),
};

export function useLandingActions(
  panel: PanelState,
  landing: Read<TaskLandingState>,
): { buttons: LandingButtons; busy: LandingAction | null; act: (action: LandingAction) => Promise<void>; refused: string | null; dialog: ReactNode } {
  const t = useTranslations('work.landing');
  const { api, task, detail, definition, allowed } = panel;
  const { confirm, dialog } = useConfirm();
  const [busy, setBusy] = useState<LandingAction | null>(null);
  const [refused, setRefused] = useState<string | null>(null);
  const buttons = landingButtons({ allowed, task, definition, state: landing.value, history: detail.history });

  // A landing that started or ended since: what was refused before says nothing of it.
  const { landing: latest, starting } = landing.value ?? {};
  const about = landing.value ? [task.stage, latest?.started_at, latest?.status, starting].join(' ') : null;
  useEffect(() => {
    if (about !== null) setRefused(null);
  }, [about]);

  const act = async (action: LandingAction) => {
    if (busy) return;
    if (action === 'discard') {
      const sure = await confirm({
        title: t('discard.title'),
        description: t('discard.detail'),
        confirmLabel: t('discard.confirm'),
      });
      if (!sure) return;
    }
    setBusy(action);
    setRefused(null);
    try {
      if (action === 'land' || action === 'retry') await api.land(task.id);
      else if (action === 'reopen') await api.land(task.id, true);
      else if (action === 'discard') await api.discardLanding(task.id);
      else await api.openPullRequest(task.id);
      toast({ tone: 'success', title: translate(STARTED[action]) });
      landing.reload();
      panel.done();
    } catch (error) {
      setRefused(`${translate(REFUSED[action])}: ${errorMessage(error)}`);
      panel.report(error, translate(REFUSED[action]));
      landing.reload();
    } finally {
      setBusy(null);
    }
  };

  return { buttons, busy, act, refused, dialog };
}
