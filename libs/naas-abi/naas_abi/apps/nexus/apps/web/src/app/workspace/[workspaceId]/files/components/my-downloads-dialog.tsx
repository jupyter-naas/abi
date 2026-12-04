'use client';

import { useState } from 'react';
import { Archive, Download, Inbox, Trash2, X } from 'lucide-react';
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
  const [error, setError] = useState<string | null>(null);
  const [working, setWorking] = useState<string | null>(null);
  const anyInFlight = jobs === null || jobs.some(isInFlight);

  usePoll(
    async (signal) => {
      try {
        const listed = await listArchiveJobs(undefined, signal);
        if (!signal.aborted) setJobs(listed);
      } catch {
        if (!signal.aborted) {
          setError('Your downloads could not be loaded. Try again later.');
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
      title="My downloads"
      description="Folder archives prepared for you. Each is kept for a day once ready."
      icon={<Archive size={18} />}
      size="lg"
      onClose={onClose}
      data-testid="my-downloads-dialog"
      footer={
        <Button variant="secondary" onClick={onClose}>
          Close
        </Button>
      }
    >
      {error ? (
        <Notice tone="error" className="mb-3">
          {error}
        </Notice>
      ) : null}
      {jobs === null ? (
        <Loading label="Loading your downloads…" />
      ) : jobs.length === 0 ? (
        <EmptyState
          icon={<Inbox size={22} />}
          title="No archives"
          description="Prepare a folder's archive from its menu in Files: it appears here until it expires."
        />
      ) : (
        <ul className="divide-y divide-border border border-border" data-testid="my-downloads-list">
          {jobs.map((job) => {
            const row = downloadRow(job);
            const busy = working === job.id;
            return (
              <li key={job.id} className="flex items-center gap-3 px-3 py-2 text-sm" data-testid="my-downloads-row">
                <div className="min-w-0 flex-1">
                  <p className="truncate font-medium" title={job.path}>
                    {row.name}
                  </p>
                  <p className="truncate text-xs text-muted-foreground">
                    {[row.status, row.size, row.note].filter(Boolean).join(' · ')}
                  </p>
                </div>
                {row.canDownload ? (
                  <Button size="sm" variant="secondary" disabled={busy} onClick={() => void download(job)}>
                    {busy ? <Spinner size={14} /> : <Download size={14} />}
                    Download
                  </Button>
                ) : null}
                <Button
                  size="sm"
                  variant="destructive-ghost"
                  disabled={busy}
                  onClick={() => void remove(job)}
                  aria-label={`${row.removeLabel} ${row.name}`}
                >
                  {row.removeLabel === 'Cancel' ? <X size={14} /> : <Trash2 size={14} />}
                  {row.removeLabel}
                </Button>
              </li>
            );
          })}
        </ul>
      )}
    </Dialog>
  );
}
