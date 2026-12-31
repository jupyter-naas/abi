'use client';

/**
 * At the top of the task page, on each tab: a sandbox of the task stays, why, and what takes it away.
 * One notice for all of it: a task that finished with nothing to land (its project names no
 * repository) says that its work is only there. When the person of the sandbox left the workspace, an
 * administrator takes the work over from here.
 *
 * A take-over waits for a person, so it is a request card. The other reasons are calm: a landing that
 * failed has its own alert above (`LandingAlert`), and amber means "needs you".
 *
 * The panel's read of the landing and the task's own read keep it up to date. A landing that is not
 * read says nothing here: the Changes tab says it.
 */
import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Notice } from '@/components/ui/notice';
import { RequestCard } from '@/components/ui/request-card';
import { Spinner } from '@/components/ui/spinner';
import { toast } from '@/components/ui/toast';
import { errorMessage } from '@/lib/work/api';
import { keptWords } from '@/lib/work/kept-sandbox';
import { nothingToLand } from '@/lib/work/landing';
import { may, type TakeOver, type TaskLandingState } from '@/lib/work/types';
import type { PanelState } from './panel-state';

export function KeptSandboxNotice({ panel, landing }: { panel: PanelState; landing: TaskLandingState | null }) {
  const t = useTranslations('work.kept');
  const { api, task, detail, allowed } = panel;
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const nothing = nothingToLand(landing?.landing);
  const words = keptWords(detail.kept ?? [], nothing);
  if (words === null) return null;
  const canTakeOver = may(allowed, 'TakeOverWork');

  const saved = (taken: TakeOver): string =>
    [
      taken.running && t('takingLong'),
      taken.branch !== null && t('onBranch', { branch: taken.branch }),
      taken.file !== null && t('inFile', { file: taken.file }),
      !taken.running && taken.branch === null && taken.file === null && t('allThere'),
      taken.left.length > 0 && t('stays', { rest: taken.left.join(', ') }),
    ]
      .filter(Boolean)
      .join(' ');

  const takeOver = async () => {
    setBusy(true);
    setRefused(null);
    try {
      const taken = await api.takeOver(task.id);
      toast({ tone: taken.running ? 'info' : 'success', title: taken.running ? t('taking') : t('took'), detail: saved(taken) });
    } catch (error) {
      setRefused(errorMessage(error));
    } finally {
      setBusy(false);
      setAsking(false);
      panel.reload();
    }
  };

  const lines = words.lines.map((line) => <p key={line}>{line}</p>);
  if (!words.personLeft) {
    return (
      <div data-testid="work-kept-sandbox">
        <Notice tone={nothing ? 'warning' : 'info'}>{lines}</Notice>
      </div>
    );
  }
  const reason = refused ?? words.refused;
  const mine = canTakeOver && !words.taking;
  return (
    <>
      <RequestCard
        tone={mine ? 'need' : 'wait'}
        data-testid="work-kept-sandbox"
        title={words.taking ? t('taking') : t('leftTitle')}
        reason={
          <>
            {lines}
            {!canTakeOver && !words.taking && <p>{t('adminCan')}</p>}
          </>
        }
        actions={
          mine ? (
            <Button size="sm" disabled={busy} onClick={() => setAsking(true)} data-testid="work-take-over">
              {busy && <Spinner size={12} />}
              {t('takeOver')}
            </Button>
          ) : undefined
        }
      >
        {reason && !words.taking && (
          <div data-testid="work-take-over-refused">
            <Notice tone="error">{t('refused', { reason })}</Notice>
          </div>
        )}
      </RequestCard>
      <ConfirmDialog
        open={asking}
        title={t('confirm.title', { id: task.id })}
        description={t('confirm.detail')}
        confirmLabel={t('takeOver')}
        destructive={false}
        busy={busy}
        onConfirm={() => void takeOver()}
        onCancel={() => setAsking(false)}
      />
    </>
  );
}
