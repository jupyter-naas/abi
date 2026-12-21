'use client';

import { useEffect } from 'react';
import { toast } from '@/components/ui/toast';
import { msg } from '@/i18n/message';
import { viewFlagActive } from '@/lib/view-flag';
import { useArchiveJobsStore } from '@/stores/archive-jobs';
import {
  createArchiveWatcher,
  failedToastText,
  listArchiveJobs,
  readyToastText,
  saveArchiveJob,
  type ArchiveJob,
} from '@/app/workspace/[workspaceId]/files/lib/archive-jobs';

/** "Archive “docs.zip” is ready (1.2 GB)" — Download — "Available until 14:30 (24 h)". Stays until dismissed. */
export function announceArchiveReady(job: ArchiveJob): void {
  const text = readyToastText(job);
  toast({
    tone: 'success',
    ...text,
    duration: 0,
    action: {
      label: msg('common.download'),
      onClick: () => {
        void saveArchiveJob(job).then((failed) => {
          if (failed) toast.error(msg('files.archiveJob.downloadFailed', { name: job.filename }), failed);
        });
      },
    },
  });
}

export function announceArchiveFailed(job: ArchiveJob): void {
  const text = failedToastText(job);
  toast.error(text.title, text.detail);
}

/**
 * Mounted once in the workspace shell (#1786 S2): while an archive this browser asked
 * for is being prepared, asks for the person's archives every few seconds, wherever
 * they are, and says when each is ready or failed. Nothing is asked while none is in
 * flight, and nothing in a view (the archives are the person's own).
 */
export function ArchiveJobsWatcher() {
  const watching = useArchiveJobsStore((state) => state.watched.length > 0);
  const active = watching && !viewFlagActive();

  useEffect(() => {
    if (!active) return;
    const store = useArchiveJobsStore.getState;
    const watcher = createArchiveWatcher({
      list: () => listArchiveJobs(),
      watched: () => store().watched,
      attended: (id) => store().attended.includes(id),
      onSettled: (id, outcome, job) => {
        store().unwatch(id);
        if (outcome === 'ready' && job) announceArchiveReady(job);
        if (outcome === 'failed' && job) announceArchiveFailed(job);
      },
      schedule: (run, ms) => window.setTimeout(run, ms),
      cancel: (handle) => window.clearTimeout(handle as number),
      hidden: () => document.hidden,
    });
    watcher.start();
    return () => watcher.stop();
  }, [active]);

  return null;
}
