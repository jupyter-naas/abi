'use client';

import { useState } from 'react';
import { Archive, Download, Inbox, Trash2, X } from 'lucide-react';
import { useTranslations } from 'next-intl';
import { msg, useText, type Text } from '@/i18n/message';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { Loading, Spinner } from '@/components/ui/spinner';
import { usePoll } from '@/app/settings/system/use-poll';
import { useArchiveJobsStore } from '@/stores/archive-jobs';
import {
  downloadRow,
  isInFlight,
  listArchiveJobs,
  removeArchiveJob,
  saveArchiveJob,
  type ArchiveJob,
} from '../lib/archive-jobs';

export const MY_DOWNLOADS_POLL_MS = 2_000;

/**
 * File › My downloads (#1786 S2): the person's prepared archives that have not
 * expired, with their status, size and expiry; Download a ready one, cancel one in
 * flight, remove one finished. Read again every 2 s while any is in flight.
 */
export function MyDownloadsDialog({ onClose }: { onClose: () => void }) {
  const [jobs, setJobs] = useState<ArchiveJob[] | null>(null);
  const t = useTranslations('files.myDownloads');
  const tc = useTranslations('common');
  const text = useText();
  const [error, setError] = useState<Text | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const anyInFlight = jobs === null || jobs.some(isInFlight);

  usePoll(
    async (signal) => {
      try {
        const listed = await listArchiveJobs(undefined, signal);
        if (!signal.aborted) setJobs(listed);
      } catch {
        if (!signal.aborted) {
          setError(msg('files.myDownloads.loadFailed'));
          setJobs((previous) => previous ?? []);
        }
      }
    },
    MY_DOWNLOADS_POLL_MS,
    anyInFlight,
    [],
  );

  const download = async (job: ArchiveJob) => {
    setWorking(job.id);
    setError(null);
    try {
      const failed = await saveArchiveJob(job);
      if (failed) setError(failed);
    } finally {
      setWorking(null);
    }
  };

  const remove = async (job: ArchiveJob) => {
    setWorking(job.id);
    setError(null);
    try {
      const removed = await removeArchiveJob(job.id);
      if (!removed.ok) {
        setError(removed.message);
        return;
      }
      useArchiveJobsStore.getState().unwatch(job.id);
      setJobs((previous) => (previous ?? []).filter((known) => known.id !== job.id));
    } finally {
      setWorking(null);
    }
  };

  return (
    <Dialog
      title={t('title')}
      description={t('description')}
      icon={<Archive size={18} />}
      size="lg"
      onClose={onClose}
      data-testid="my-downloads-dialog"
      footer={
        <Button variant="secondary" onClick={onClose}>
          {tc('close')}
        </Button>
      }
    >
      {error ? (
        <Notice tone="error" className="mb-3">
          {text(error)}
        </Notice>
      ) : null}
      {jobs === null ? (
        <Loading label={t('loading')} />
      ) : jobs.length === 0 ? (
        <EmptyState
          icon={<Inbox size={22} />}
          title={t('emptyTitle')}
          description={t('emptyDescription')}
        />
      ) : (
        <ul className="divide-y divide-border border border-border" data-testid="my-downloads-list">
          {jobs.map((job) => {
            const row = downloadRow(job);
            const busy = working === job.id;
            return (
              <li key={job.id} className="flex items-center gap-3 px-3 py-2 text-sm" data-testid="my-downloads-row">
                <div className="min-w-0 flex-1">
                  <p dir="auto" className="truncate font-medium own-direction" title={job.path}>
                    {row.name}
                  </p>
                  <p className="truncate text-xs text-muted-foreground">
                    {[text(row.status), row.size, text(row.note)].filter(Boolean).join(' · ')}
                  </p>
                </div>
                {row.canDownload ? (
                  <Button size="sm" variant="secondary" disabled={busy} onClick={() => void download(job)}>
                    {busy ? <Spinner size={14} /> : <Download size={14} />}
                    {tc('download')}
                  </Button>
                ) : null}
                <Button
                  size="sm"
                  variant="destructive-ghost"
                  disabled={busy}
                  onClick={() => void remove(job)}
                  aria-label={t(row.removeLabel === 'cancel' ? 'cancelArchive' : 'removeArchive', { name: row.name })}
                >
                  {row.removeLabel === 'cancel' ? <X size={14} /> : <Trash2 size={14} />}
                  {tc(row.removeLabel)}
                </Button>
              </li>
            );
          })}
        </ul>
      )}
    </Dialog>
  );
}
