/**
 * What the "Prepare archive" dialog shows, for each state of its job (#1786 S2).
 * No React: the dialog renders it, and a test reads it.
 */

import {
  archiveProgress,
  archiveSize,
  availableUntil,
  isInFlight,
  preparingTitle,
  progressDetail,
  type ArchiveJob,
} from './archive-jobs';
import { describeArchiveJobFailure } from './download-errors';

export type PrepareState =
  /** The folder is being planned (one listing) and the job asked for. */
  | { phase: 'asking' }
  /** The API said no: too large, too many in flight, no access. */
  | { phase: 'refused'; message: string }
  /** The job, as last read; `error` when its download failed. */
  | { phase: 'job'; job: ArchiveJob; error?: string };

/** The dialog's buttons, left to right; the last one is the primary. */
export type PrepareAction = 'cancel' | 'background' | 'close' | 'download';

export interface PrepareView {
  title: string;
  description?: string;
  /** The bar (figures, or none for "going on"); no bar when undefined. */
  progress?: { value?: number; max?: number };
  detail?: string;
  error?: string;
  tone: 'neutral' | 'danger';
  actions: PrepareAction[];
}

export const PREPARE_ACTION_LABELS: Record<PrepareAction, string> = {
  cancel: 'Cancel',
  background: 'Continue in the background',
  close: 'Close',
  download: 'Download',
};

function sentence(text: string): string {
  return `${text.charAt(0).toUpperCase()}${text.slice(1)}.`;
}

export function prepareArchiveView(state: PrepareState, folderName: string, timeZone?: string): PrepareView {
  if (state.phase === 'asking') {
    return {
      title: 'Preparing archive',
      description: `Counting the files of “${folderName}”…`,
      progress: {},
      tone: 'neutral',
      actions: ['background'],
    };
  }
  if (state.phase === 'refused') {
    return {
      title: 'The archive could not be prepared',
      description: state.message,
      tone: 'danger',
      actions: ['close'],
    };
  }
  const { job, error } = state;
  if (isInFlight(job)) {
    return {
      title: preparingTitle(job),
      description: `“${job.filename}” is built on the server: you can leave this page, you will be told when it is ready.`,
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
        title: `Archive “${job.filename}” is ready (${archiveSize(job)})`,
        description: until ? sentence(until) : undefined,
        progress: archiveProgress(job),
        error,
        tone: 'neutral',
        actions: ['close', 'download'],
      };
    }
    case 'failed':
      return {
        title: `Archive “${job.filename}” could not be prepared`,
        description: describeArchiveJobFailure(job.error_code),
        tone: 'danger',
        actions: ['close'],
      };
    case 'cancelled':
      return { title: 'Archive cancelled', description: `“${job.filename}” was not prepared.`, tone: 'neutral', actions: ['close'] };
    default:
      return {
        title: 'Archive expired',
        description: `“${job.filename}” is no longer kept. Prepare it again.`,
        tone: 'neutral',
        actions: ['close'],
      };
  }
}
