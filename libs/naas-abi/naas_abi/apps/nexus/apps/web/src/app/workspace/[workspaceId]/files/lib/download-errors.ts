import { msg, type Message, type Text } from '@/i18n/message';
import { formatter, type Formatter } from '@/i18n/format';

/**
 * Why a download from Files failed, in a sentence that says what to do (#1786).
 *
 * A folder is zipped by the API while it streams (`GET /api/files/archive/...`):
 * past its limits it answers 413 `archive_too_large` before any byte, past the
 * archives it builds at once 429 `archive_busy`. A connection cut mid-stream (a
 * proxy timeout, a dropped network) makes `fetch` or `blob()` reject with a bare
 * `TypeError` ("Failed to fetch"), which a person must never see as such.
 *
 * Shared by the folder and the file downloads, and by the archives prepared in
 * the background (S2, kind `archive`): asked for with `POST /api/files/archives`
 * (the same 413 body, with `prepared: true` past their own limits; 429
 * `archive_busy` past the archives a person may have in flight) and downloaded
 * once ready (409 `archive_not_ready`, 410 `archive_expired`). A folder past the
 * limits of a download made at once can still be prepared: `canPrepareInBackground`.
 */

export type DownloadKind = 'folder' | 'file' | 'archive';

export interface DownloadFailure {
  /** The HTTP status, when the server answered. */
  status?: number;
  /** The parsed JSON body of an error response, if any. */
  body?: unknown;
  /** Seconds from `Retry-After`. */
  retryAfter?: number;
  /** What `fetch` or `blob()` threw. */
  error?: unknown;
}

export type DownloadResult =
  | { ok: true; blob: Blob }
  | { ok: false; message: Text; failure: DownloadFailure };

const SIZE_UNITS = ['byte', 'kilobyte', 'megabyte', 'gigabyte', 'terabyte'] as const;

/**
 * `500 MB`, `3,2 Go`: binary steps (the API's limits are binary), in the page's language. Code
 * outside components uses the page's formatter.
 */
export function formatDownloadBytes(bytes: number, format: Formatter = formatter()): string {
  let value = Math.max(0, bytes);
  let unit = 0;
  while (value >= 1024 && unit < SIZE_UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return format.number(unit === 0 ? Math.round(value) : value, {
    style: 'unit',
    unit: SIZE_UNITS[unit],
    unitDisplay: 'short',
    maximumFractionDigits: unit === 0 ? 0 : 1,
  });
}

function field(body: unknown, key: string): unknown {
  return body && typeof body === 'object' ? (body as Record<string, unknown>)[key] : undefined;
}

function numberField(body: unknown, key: string): number | undefined {
  const value = field(body, key);
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

function isNetworkError(error: unknown): boolean {
  if (error instanceof TypeError) return true;
  return error instanceof Error && error.name === 'AbortError';
}

function tooLarge(body: unknown): Message | null {
  const fileCount = numberField(body, 'file_count');
  const totalBytes = numberField(body, 'total_bytes');
  const maxFiles = numberField(body, 'max_files');
  const maxBytes = numberField(body, 'max_bytes');
  if (fileCount === undefined || totalBytes === undefined || maxFiles === undefined || maxBytes === undefined) {
    return null;
  }
  const truncated = field(body, 'truncated') === true;
  const found = !truncated ? 'counted' : fileCount > maxFiles ? 'files' : totalBytes > maxBytes ? 'bytes' : 'limits';
  return msg('files.download.tooLarge', {
    prepared: field(body, 'prepared') === true ? 'yes' : 'no',
    found,
    fileCount,
    totalBytes: formatDownloadBytes(totalBytes),
    maxFiles,
    maxBytes: formatDownloadBytes(maxBytes),
  });
}

function busy(body: unknown, retryAfter: number | undefined, kind: DownloadKind): Message {
  if (field(body, 'scope') === 'user' && kind === 'archive') {
    const most = numberField(body, 'max_per_user');
    return most === undefined
      ? msg('files.download.busyArchives')
      : msg('files.download.busyArchivesAtMost', { most });
  }
  if (field(body, 'scope') === 'user') return msg('files.download.busyUser');
  return retryAfter && retryAfter > 0
    ? msg('files.download.busyRetryIn', { seconds: retryAfter })
    : msg('files.download.busyRetrySoon');
}

/**
 * The sentence for a failed download of a folder (the default) or a file: a message of the
 * catalog, or the server's own sentence (shown as received).
 */
export function describeDownloadError(failure: DownloadFailure, kind: DownloadKind = 'folder'): Text {
  const { status, body, retryAfter, error } = failure;
  if (status === undefined) {
    if (error !== undefined && isNetworkError(error)) {
      return kind === 'folder' ? msg('files.download.interruptedFolder') : msg('files.download.interrupted');
    }
    return msg('files.download.failed');
  }
  const code = field(body, 'code');
  if (status === 413 && code === 'archive_too_large') {
    const message = tooLarge(body);
    if (message) return message;
  }
  if (status === 429 && code === 'archive_busy') return busy(body, retryAfter, kind);
  if (status === 410) return msg('files.download.expired');
  if (status === 409 && code === 'archive_not_ready') return msg('files.download.notReady');
  if (status === 401) return msg('files.download.sessionExpired');
  if (status === 403) return msg('files.download.forbidden', { kind });
  if (status === 404) return msg('files.download.notFound', { kind });
  if (status === 503 && kind === 'archive') return msg('files.download.archivesUnavailable');
  if (status >= 500) {
    return kind === 'file' ? msg('files.download.serverFile') : msg('files.download.serverArchive');
  }
  const detail = field(body, 'detail');
  if (typeof detail === 'string' && detail.trim() && !/failed to fetch/i.test(detail)) return detail;
  return msg('files.download.failed');
}

/**
 * A folder refused because it is past the limits of a download made at once, and
 * not past those of an archive prepared in the background: offer to prepare one.
 */
export function canPrepareInBackground(failure: DownloadFailure): boolean {
  return (
    failure.status === 413 &&
    field(failure.body, 'code') === 'archive_too_large' &&
    field(failure.body, 'prepared') !== true
  );
}

/** Why an archive could not be prepared (a job's `error_code`), and what to do. */
export function describeArchiveJobFailure(errorCode: string | null | undefined): Message {
  switch (errorCode) {
    case 'archive_too_large':
    case 'folder_not_found':
    case 'read_failed':
    case 'interrupted':
    case 'storage_failed':
      return msg('files.archiveJob.failure', { code: errorCode });
    default:
      return msg('files.archiveJob.failure', { code: 'other' });
  }
}

export async function readFailure(response: Response): Promise<DownloadFailure> {
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    body = undefined;
  }
  const retryAfter = Number.parseInt(response.headers.get('retry-after') ?? '', 10);
  return {
    status: response.status,
    body,
    retryAfter: Number.isFinite(retryAfter) ? retryAfter : undefined,
  };
}

/**
 * Runs a download request and reads its body, or says why it failed. Never
 * throws: a rejected `fetch` or `blob()` becomes the interrupted message.
 */
export async function downloadBlob(request: () => Promise<Response>, kind: DownloadKind): Promise<DownloadResult> {
  let response: Response;
  try {
    response = await request();
  } catch (error) {
    return { ok: false, message: describeDownloadError({ error }, kind), failure: { error } };
  }
  if (!response.ok) {
    const failure = await readFailure(response);
    return { ok: false, message: describeDownloadError(failure, kind), failure };
  }
  try {
    return { ok: true, blob: await response.blob() };
  } catch (error) {
    return { ok: false, message: describeDownloadError({ error }, kind), failure: { error } };
  }
}
