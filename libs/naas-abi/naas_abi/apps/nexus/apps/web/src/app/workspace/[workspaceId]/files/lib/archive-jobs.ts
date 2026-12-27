/**
 * Folder archives prepared in the background (#1786 S2).
 *
 * A folder past the limits of a download made at once is prepared by the API as a
 * job (`POST /api/files/archives`), built by a worker into storage while the person
 * goes on, and downloaded once ready, until it expires (24 h by default). The
 * dialog follows one job (every 2 s); the workspace shell keeps a light watch on
 * the jobs this browser asked for, while any is in flight, and says when each is
 * ready (a toast with Download) or failed; My downloads lists them all.
 *
 * No React here: the API calls, the sentences, and the watch as a controller with
 * its timers given, so each is tested on its own.
 */

import { msg, type Message, type Text } from '@/i18n/message';
import { formatter } from '@/i18n/format';
import { authFetch } from '@/stores/auth';
import {
  describeArchiveJobFailure,
  describeDownloadError,
  downloadBlob,
  formatDownloadBytes,
  readFailure,
  type DownloadFailure,
  type DownloadResult,
} from './download-errors';

export const ARCHIVES_API = '/api/files/archives';

export type ArchiveJobStatus = 'pending' | 'running' | 'ready' | 'failed' | 'cancelled' | 'expired';

/** A prepared archive, as `GET /api/files/archives/{id}` answers it. Times are ISO, UTC. */
export interface ArchiveJob {
  id: string;
  status: ArchiveJobStatus;
  scope: string;
  workspace_id: string | null;
  path: string;
  filename: string;
  file_count: number;
  total_bytes: number;
  done_files: number;
  done_bytes: number;
  archive_bytes: number | null;
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  expires_at: string | null;
}

export type Fetcher = (url: string, init?: RequestInit) => Promise<Response>;

const defaultFetch: Fetcher = (url, init) => authFetch(url, init);

export function isInFlight(job: Pick<ArchiveJob, 'status'>): boolean {
  return job.status === 'pending' || job.status === 'running';
}

// -- the API ---------------------------------------------------------------------------

export type PrepareResult =
  | { ok: true; job: ArchiveJob }
  | { ok: false; message: Text; failure: DownloadFailure };

/** Asks for a folder's archive. `scope` as the Files page sends it (none: a workspace's). */
export async function prepareArchive(
  input: { path: string; workspaceId: string; scope?: string | null },
  fetcher: Fetcher = defaultFetch,
): Promise<PrepareResult> {
  const body: Record<string, string> = { path: input.path, workspace_id: input.workspaceId };
  if (input.scope) body.scope = input.scope;
  let response: Response;
  try {
    response = await fetcher(ARCHIVES_API, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  } catch (error) {
    return { ok: false, message: describeDownloadError({ error }, 'archive'), failure: { error } };
  }
  if (!response.ok) {
    const failure = await readFailure(response);
    return { ok: false, message: describeDownloadError(failure, 'archive'), failure };
  }
  return { ok: true, job: (await response.json()) as ArchiveJob };
}

/** One job; null when it is gone (removed, or never this person's). Throws on other failures. */
export async function fetchArchiveJob(
  id: string,
  fetcher: Fetcher = defaultFetch,
  signal?: AbortSignal,
): Promise<ArchiveJob | null> {
  const response = await fetcher(`${ARCHIVES_API}/${encodeURIComponent(id)}`, { signal });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`archive ${id}: ${response.status}`);
  return (await response.json()) as ArchiveJob;
}

/** The person's archives that have not expired, newest first. Throws when the API fails. */
export async function listArchiveJobs(fetcher: Fetcher = defaultFetch, signal?: AbortSignal): Promise<ArchiveJob[]> {
  const response = await fetcher(ARCHIVES_API, { signal });
  if (!response.ok) throw new Error(`archives: ${response.status}`);
  const body = (await response.json()) as { archives?: ArchiveJob[] };
  return Array.isArray(body.archives) ? body.archives : [];
}

/** Cancels a job in flight, or removes a finished one and its zip. Gone already is fine. */
export async function removeArchiveJob(
  id: string,
  fetcher: Fetcher = defaultFetch,
): Promise<{ ok: true } | { ok: false; message: Text }> {
  try {
    const response = await fetcher(`${ARCHIVES_API}/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (response.ok || response.status === 404) return { ok: true };
    return { ok: false, message: describeDownloadError(await readFailure(response), 'archive') };
  } catch (error) {
    return { ok: false, message: describeDownloadError({ error }, 'archive') };
  }
}

/**
 * The zip, read whole by the browser (the session is a header, not a cookie a link
 * would carry). Never throws: a failure comes back with its sentence.
 */
export function downloadArchiveJob(job: Pick<ArchiveJob, 'id'>, fetcher: Fetcher = defaultFetch): Promise<DownloadResult> {
  return downloadBlob(() => fetcher(`${ARCHIVES_API}/${encodeURIComponent(job.id)}/download`), 'archive');
}

/** Hands a blob to the browser as a download named `name`. */
export function saveBlob(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** Downloads a ready archive and hands it to the browser: null, or why it failed. */
export async function saveArchiveJob(
  job: Pick<ArchiveJob, 'id' | 'filename'>,
  fetcher: Fetcher = defaultFetch,
): Promise<Text | null> {
  const result = await downloadArchiveJob(job, fetcher);
  if (!result.ok) return result.message;
  saveBlob(result.blob, job.filename);
  return null;
}

// -- what is said of a job ---------------------------------------------------------------
// Messages of the catalog (`files.archiveJob`), translated where they are shown.

/** "Preparing archive: 12,480 files, 3.2 GB". */
export function preparingTitle(job: Pick<ArchiveJob, 'file_count' | 'total_bytes'>): Message {
  return msg('files.archiveJob.preparing', { count: job.file_count, size: formatDownloadBytes(job.total_bytes) });
}

/** The bar's figures: bytes read of the folder's; none while it waits. */
export function archiveProgress(job: ArchiveJob): { value?: number; max?: number } {
  if (job.status === 'pending') return {};
  if (job.status === 'ready') return { value: 1, max: 1 };
  return { value: job.done_bytes, max: job.total_bytes };
}

/** Under the bar: "Waiting for a free worker…", "1,200 of 12,480 files · 1.1 GB of 3.2 GB". */
export function progressDetail(job: ArchiveJob): Message {
  if (job.status === 'pending') return msg('files.archiveJob.waitingWorker');
  return msg('files.archiveJob.progress', {
    done: job.done_files,
    count: job.file_count,
    doneSize: formatDownloadBytes(job.done_bytes),
    size: formatDownloadBytes(job.total_bytes),
  });
}

/** The zip's size once ready, else the folder's. */
export function archiveSize(job: Pick<ArchiveJob, 'archive_bytes' | 'total_bytes'>): string {
  return formatDownloadBytes(job.archive_bytes ?? job.total_bytes);
}

/** "14:30", in the page's language and the person's time zone (or `timeZone`). */
export function clockTime(iso: string, timeZone?: string): string {
  return formatter().dateTime(new Date(iso), { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone });
}

/** "Available until 14:30 (24 h).": the hour it goes, and how long it is kept. */
export function availableUntil(
  job: Pick<ArchiveJob, 'expires_at' | 'finished_at'>,
  timeZone?: string,
): Message | null {
  if (!job.expires_at) return null;
  const until = clockTime(job.expires_at, timeZone);
  const hours = job.finished_at
    ? Math.round((Date.parse(job.expires_at) - Date.parse(job.finished_at)) / 3_600_000)
    : 0;
  return hours > 0
    ? msg('files.archiveJob.availableUntilFor', { until, hours })
    : msg('files.archiveJob.availableUntil', { until });
}

/** The title of a ready archive: "Archive “docs.zip” is ready (1.2 GB)". */
export function readyTitle(job: ArchiveJob): Message {
  return msg('files.archiveJob.ready', { name: job.filename, size: archiveSize(job) });
}

/** The title of an archive that could not be prepared. */
export function failedTitle(job: Pick<ArchiveJob, 'filename'>): Message {
  return msg('files.archiveJob.failed', { name: job.filename });
}

/** The toast of a ready archive: "Archive “docs.zip” is ready (1.2 GB)" — "Available until 14:30 (24 h)." */
export function readyToastText(job: ArchiveJob, timeZone?: string): { title: Message; detail?: Message } {
  const until = availableUntil(job, timeZone);
  return { title: readyTitle(job), detail: until ?? undefined };
}

/** The toast of a failed archive, with what to do. */
export function failedToastText(job: Pick<ArchiveJob, 'filename' | 'error_code'>): { title: Message; detail: Message } {
  return { title: failedTitle(job), detail: describeArchiveJobFailure(job.error_code) };
}

/** A row's status in My downloads. */
export function statusLabel(job: ArchiveJob): Message {
  if (job.status === 'running') {
    const percent = job.total_bytes > 0 ? Math.floor((job.done_bytes / job.total_bytes) * 100) : 0;
    return msg('files.archiveJob.running', { percent: Math.min(99, percent) / 100 });
  }
  return msg('files.archiveJob.status', { status: job.status });
}

export interface DownloadRow {
  id: string;
  name: string;
  status: Message;
  size: string;
  /** "until 14:30", or the reason it failed; null while in flight. */
  note: Message | null;
  canDownload: boolean;
  /** Cancel while in flight, else Remove. */
  removeLabel: 'cancel' | 'remove';
}

export function downloadRow(job: ArchiveJob, timeZone?: string): DownloadRow {
  let note: Message | null = null;
  if (job.status === 'ready') {
    note = job.expires_at ? msg('files.archiveJob.until', { until: clockTime(job.expires_at, timeZone) }) : null;
  } else if (job.status === 'failed') note = describeArchiveJobFailure(job.error_code);
  return {
    id: job.id,
    name: job.filename,
    status: statusLabel(job),
    size: archiveSize(job),
    note,
    canDownload: job.status === 'ready',
    removeLabel: isInFlight(job) ? 'cancel' : 'remove',
  };
}

// -- the watch -----------------------------------------------------------------------------

export type ArchiveOutcome = 'ready' | 'failed' | 'gone';

export interface ArchiveWatcherOptions {
  /** The person's jobs (`GET /api/files/archives`). */
  list: () => Promise<ArchiveJob[]>;
  /** The jobs to say something of when they end (asked for in this browser). */
  watched: () => readonly string[];
  /** A job a dialog is showing: the dialog says how it ended, not a toast. */
  attended?: (id: string) => boolean;
  /** A watched job ended: `job` is undefined when it is gone. */
  onSettled: (id: string, outcome: ArchiveOutcome, job?: ArchiveJob) => void;
  intervalMs?: number;
  schedule?: (run: () => void, ms: number) => unknown;
  cancel?: (handle: unknown) => void;
  /** A hidden page skips its turns (and asks when it is shown again). */
  hidden?: () => boolean;
}

export interface ArchiveWatcher {
  start(): void;
  stop(): void;
  running(): boolean;
}

export const WATCH_INTERVAL_MS = 5_000;

/**
 * Asks for the person's jobs every `intervalMs` while any watched job is in flight,
 * and stops on its own once none is: no request at all while nothing is prepared.
 * A failed request is tried again at the next turn.
 */
export function createArchiveWatcher(options: ArchiveWatcherOptions): ArchiveWatcher {
  const interval = options.intervalMs ?? WATCH_INTERVAL_MS;
  const schedule = options.schedule ?? ((run, ms) => setTimeout(run, ms));
  const cancel = options.cancel ?? ((handle) => clearTimeout(handle as ReturnType<typeof setTimeout>));
  let active = false;
  let handle: unknown;
  let busy = false;

  const next = () => {
    if (!active) return;
    if (options.watched().length === 0) {
      active = false;
      return;
    }
    handle = schedule(() => {
      handle = undefined;
      void turn();
    }, interval);
  };

  const settle = (jobs: ArchiveJob[]) => {
    const byId = new Map(jobs.map((job) => [job.id, job]));
    for (const id of [...options.watched()]) {
      if (options.attended?.(id)) continue;
      const job = byId.get(id);
      if (!job || job.status === 'cancelled' || job.status === 'expired') options.onSettled(id, 'gone', job);
      else if (job.status === 'ready') options.onSettled(id, 'ready', job);
      else if (job.status === 'failed') options.onSettled(id, 'failed', job);
    }
  };

  const turn = async () => {
    if (!active || busy) return;
    if (options.hidden?.()) {
      next();
      return;
    }
    busy = true;
    try {
      settle(await options.list());
    } catch {
      // The next turn asks again.
    } finally {
      busy = false;
    }
    next();
  };

  return {
    start() {
      if (active) return;
      if (options.watched().length === 0) return;
      active = true;
      void turn();
    },
    stop() {
      active = false;
      if (handle !== undefined) cancel(handle);
      handle = undefined;
    },
    running: () => active,
  };
}
