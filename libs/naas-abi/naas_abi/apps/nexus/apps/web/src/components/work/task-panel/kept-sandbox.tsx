'use client';

/**
 * At the top of the task page, on each tab: a sandbox of the task stays, why, and what takes it away.
 * One notice for all of it: a task that finished with nothing to land (its project names no
 * repository) says that its work is only there. When the person of the sandbox left the workspace, an
 * administrator takes the work over from here.
 *
 * The landing (`useLanding`) and the task's own read keep it up to date. A landing that is not read
 * says nothing here: the Changes tab says it.
 */
import { useState } from 'react';
import { useTranslations } from 'next-intl';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/dialogs';
import { Notice } from '@/components/ui/notice';
import { toast } from '@/components/ui/toast';
import { errorMessage } from '@/lib/work/api';
import { keptWords } from '@/lib/work/kept-sandbox';
import { nothingToLand } from '@/lib/work/landing';
import { may, type TakeOver } from '@/lib/work/types';
import type { PanelState } from './panel-state';
import { useLanding } from './use-changes';

export function KeptSandboxNotice({ panel }: { panel: PanelState }) {
  const t = useTranslations('work.kept');
  const { api, task, detail, allowed } = panel;
  const landing = useLanding(api, task.id, task.project_id);
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const words = keptWords(detail.kept ?? [], nothingToLand(landing.value?.landing));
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

  const reason = refused ?? words.refused;
  return (
    <div data-testid="work-kept-sandbox">
      <Notice
        tone={words.tone}
        className="work-panel-notice"
        action={
          words.personLeft && canTakeOver && !words.taking ? (
            <Button size="sm" variant="secondary" disabled={busy} onClick={() => setAsking(true)} data-testid="work-take-over">
              {t('takeOver')}
            </Button>
          ) : undefined
        }
      >
        {words.lines.map((line) => (
          <p key={line}>{line}</p>
        ))}
        {words.personLeft && !canTakeOver && <p>{t('adminCan')}</p>}
        {words.taking && <p>{t('taking')}</p>}
        {reason && !words.taking && <p data-testid="work-take-over-refused">{t('refused', { reason })}</p>}
      </Notice>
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
    </div>
  );
}
