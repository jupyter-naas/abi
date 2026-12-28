/**
 * What the "Prepare archive" dialog shows, for each state of its job (#1786 S2).
 * No React: the dialog renders it, and a test reads it.
 */

import { msg, type Message, type Text } from '@/i18n/message';
import {
  archiveProgress,
  availableUntil,
  failedTitle,
  isInFlight,
  preparingTitle,
  progressDetail,
  readyTitle,
  type ArchiveJob,
} from './archive-jobs';
import { describeArchiveJobFailure } from './download-errors';

export type PrepareState =
  /** The folder is being planned (one listing) and the job asked for. */
  | { phase: 'asking' }
  /** The API said no: too large, too many in flight, no access. */
  | { phase: 'refused'; message: Text }
  /** The job, as last read; `error` when its download failed. */
  | { phase: 'job'; job: ArchiveJob; error?: Text };

/** The dialog's buttons, left to right; the last one is the primary. */
/** Their words are `files.prepareArchive.actions.<action>`. */
export type PrepareAction = 'cancel' | 'background' | 'close' | 'download';

/** Messages of the catalog (`files.prepareArchive`, `files.archiveJob`), or the API's words. */
export interface PrepareView {
  title: Message;
  description?: Text;
  /** The bar (figures, or none for "going on"); no bar when undefined. */
  progress?: { value?: number; max?: number };
  detail?: Message;
  error?: Text;
  tone: 'neutral' | 'danger';
  actions: PrepareAction[];
}


export function prepareArchiveView(state: PrepareState, folderName: string, timeZone?: string): PrepareView {
  if (state.phase === 'asking') {
    return {
      title: msg('files.prepareArchive.asking'),
      description: msg('files.prepareArchive.counting', { name: folderName }),
      progress: {},
      tone: 'neutral',
      actions: ['background'],
    };
  }
  if (state.phase === 'refused') {
    return {
      title: msg('files.prepareArchive.refused'),
      description: state.message,
      tone: 'danger',
      actions: ['close'],
    };
  }
  const { job, error } = state;
  if (isInFlight(job)) {
    return {
      title: preparingTitle(job),
      description: msg('files.prepareArchive.building', { name: job.filename }),
      progress: archiveProgress(job),
      detail: progressDetail(job),
      error,
      tone: 'neutral',
      actions: ['cancel', 'background'],
    };
  }
  switch (job.status) {
    case 'ready': {
      const until = availableUntil(job, timeZone);
      return {
        title: readyTitle(job),
        description: until ?? undefined,
        progress: archiveProgress(job),
        error,
        tone: 'neutral',
        actions: ['close', 'download'],
      };
    }
    case 'failed':
      return {
        title: failedTitle(job),
        description: describeArchiveJobFailure(job.error_code),
        tone: 'danger',
        actions: ['close'],
      };
    case 'cancelled':
      return {
        title: msg('files.prepareArchive.cancelled'),
        description: msg('files.prepareArchive.cancelledDetail', { name: job.filename }),
        tone: 'neutral',
        actions: ['close'],
      };
    default:
      return {
        title: msg('files.prepareArchive.expired'),
        description: msg('files.prepareArchive.expiredDetail', { name: job.filename }),
        tone: 'neutral',
        actions: ['close'],
      };
  }
}
