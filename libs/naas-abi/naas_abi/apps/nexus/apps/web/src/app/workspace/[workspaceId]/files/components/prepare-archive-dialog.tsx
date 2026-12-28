'use client';

import { useEffect, useRef, useState } from 'react';
import { Archive } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Notice } from '@/components/ui/notice';
import { Progress } from '@/components/ui/progress';
import { Spinner } from '@/components/ui/spinner';
import { usePoll } from '@/app/settings/system/use-poll';
import { useArchiveJobsStore } from '@/stores/archive-jobs';
import {
  fetchArchiveJob,
  isInFlight,
  prepareArchive,
  removeArchiveJob,
  saveArchiveJob,
} from '../lib/archive-jobs';
import {
  prepareArchiveView,
  type PrepareAction,
  type PrepareState,
} from '../lib/prepare-archive-view';

export const PREPARE_POLL_MS = 2_000;

/**
 * Prepares a folder's archive in the background (#1786 S2): asks for it on open,
 * shows its progress (read every 2 s), and offers Cancel and "Continue in the
 * background"; once ready, Download. Leaving it (Escape, Continue in the background)
 * leaves the job to the workspace shell, which says when it is ready.
 */
export function PrepareArchiveDialog({
  folder,
  workspaceId,
  scope,
  onClose,
}: {
  folder: { name: string; path: string };
  workspaceId: string;
  scope?: string | null;
  onClose: () => void;
}) {
  const [state, setState] = useState<PrepareState>({ phase: 'asking' });
  const [busy, setBusy] = useState(false);
  const jobId = state.phase === 'job' ? state.job.id : null;
  const open = useRef(true);
  const t = useTranslations('files.prepareArchive');
  const text = useText();

  // Asked once, when it opens. A job asked for after the dialog closed is still watched.
  useEffect(() => {
    open.current = true;
    const store = useArchiveJobsStore.getState();
    void prepareArchive({ path: folder.path, workspaceId, scope }).then((result) => {
      if (!result.ok) {
        if (open.current) setState({ phase: 'refused', message: result.message });
        return;
      }
      store.watch(result.job.id);
      if (!open.current) return;
      store.attend(result.job.id);
      setState({ phase: 'job', job: result.job });
    });
    return () => {
      open.current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // The shell says how it ends once the dialog is gone.
  useEffect(() => {
    if (!jobId) return;
    return () => useArchiveJobsStore.getState().release(jobId);
  }, [jobId]);

  const inFlight = state.phase === 'job' && isInFlight(state.job);
  usePoll(
    async (signal) => {
      if (!jobId) return;
      const job = await fetchArchiveJob(jobId, undefined, signal);
      if (signal.aborted) return;
      if (!job) {
        useArchiveJobsStore.getState().unwatch(jobId);
        setState({ phase: 'refused', message: msg('files.prepareArchive.removed') });
        return;
      }
      // The dialog shows how it ended: nothing left for the shell to say.
      if (!isInFlight(job)) useArchiveJobsStore.getState().unwatch(job.id);
      setState((previous) => ({ phase: 'job', job, error: previous.phase === 'job' ? previous.error : undefined }));
    },
    PREPARE_POLL_MS,
    inFlight,
    [jobId],
  );

  const view = prepareArchiveView(state, folder.name);

  const act = async (action: PrepareAction) => {
    if (action === 'background' || action === 'close') {
      onClose();
      return;
    }
    if (state.phase !== 'job') return;
    const job = state.job;
    setBusy(true);
    try {
      if (action === 'cancel') {
        const removed = await removeArchiveJob(job.id);
        if (!removed.ok) {
          setState({ phase: 'job', job, error: removed.message });
          return;
        }
        useArchiveJobsStore.getState().unwatch(job.id);
        onClose();
        return;
      }
      const failed = await saveArchiveJob(job);
      setState({ phase: 'job', job, error: failed ?? undefined });
      if (!failed) onClose();
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title={text(view.title)}
      description={view.description ? text(view.description) : undefined}
      icon={<Archive size={18} />}
      tone={view.tone === 'danger' ? 'danger' : 'neutral'}
      onClose={onClose}
      dismissible={!busy}
      data-testid="prepare-archive-dialog"
      footer={view.actions.map((action, index) => (
        <Button
          key={action}
          variant={index === view.actions.length - 1 ? 'primary' : 'secondary'}
          disabled={busy}
          onClick={() => void act(action)}
          data-testid={`prepare-archive-${action}`}
        >
          {busy && action !== 'background' && action !== 'close' ? <Spinner size={14} /> : null}
          {t(`actions.${action}`)}
        </Button>
      ))}
    >
      {view.progress ? (
        <div className="flex flex-col gap-2">
          <Progress value={view.progress.value} max={view.progress.max} label={text(view.title)} />
          {view.detail ? <p className="text-xs text-muted-foreground">{text(view.detail)}</p> : null}
        </div>
      ) : null}
      {view.error ? (
        <Notice tone="error" className="mt-3">
          {text(view.error)}
        </Notice>
      ) : null}
    </Dialog>
  );
}
