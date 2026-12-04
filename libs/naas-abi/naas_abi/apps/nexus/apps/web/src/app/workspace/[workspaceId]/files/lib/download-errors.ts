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
  | { ok: false; message: string; failure: DownloadFailure };

const BYTE_UNITS = ['B', 'KB', 'MB', 'GB', 'TB'];

/** `500 MB`, `3.2 GB`: binary units, labelled as the Files page labels sizes. */
export function formatDownloadBytes(bytes: number): string {
  let value = Math.max(0, bytes);
  let unit = 0;
  while (value >= 1024 && unit < BYTE_UNITS.length - 1) {
    value /= 1024;
    unit += 1;
  }
  if (unit === 0) return `${Math.round(value)} B`;
  return `${value.toFixed(1).replace(/\.0$/, '')} ${BYTE_UNITS[unit]}`;
}

function count(value: number): string {
  return value.toLocaleString('en-US');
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

function tooLarge(body: unknown): string | null {
  const fileCount = numberField(body, 'file_count');
  const totalBytes = numberField(body, 'total_bytes');
  const maxFiles = numberField(body, 'max_files');
  const maxBytes = numberField(body, 'max_bytes');
  if (fileCount === undefined || totalBytes === undefined || maxFiles === undefined || maxBytes === undefined) {
    return null;
  }
  const truncated = field(body, 'truncated') === true;
  const what = field(body, 'prepared') === true ? 'prepare as an archive' : 'download at once';
  let found: string;
  if (!truncated) {
    found = `${count(fileCount)} files, ${formatDownloadBytes(totalBytes)}`;
  } else if (fileCount > maxFiles) {
    found = `more than ${count(maxFiles)} files`;
  } else if (totalBytes > maxBytes) {
    found = `more than ${formatDownloadBytes(maxBytes)}`;
  } else {
    found = 'more than the limits allow';
  }
  return (
    `This folder is too large to ${what}: ${found} ` +
    `(limit ${count(maxFiles)} files or ${formatDownloadBytes(maxBytes)}). ` +
    'Download a sub-folder instead.'
  );
}

function busy(body: unknown, retryAfter: number | undefined, kind: DownloadKind): string {
  if (field(body, 'scope') === 'user' && kind === 'archive') {
    const most = numberField(body, 'max_per_user');
    const archives = most === 1 ? 'archive' : 'archives';
    const limit = most === undefined ? '' : ` (at most ${count(most)})`;
    return `You already have ${archives} being prepared${limit}. Wait for one to finish, or cancel it in My downloads, then try again.`;
  }
  if (field(body, 'scope') === 'user') {
    return 'Another folder download of yours is still being prepared. Wait for it to finish, then try again.';
  }
  const when = retryAfter && retryAfter > 0 ? `in ${retryAfter} seconds` : 'in a moment';
  return `Too many folder downloads are being prepared right now. Try again ${when}.`;
}

/** The sentence for a failed download of a folder (the default) or a file. */
export function describeDownloadError(failure: DownloadFailure, kind: DownloadKind = 'folder'): string {
  const { status, body, retryAfter, error } = failure;
  if (status === undefined) {
    if (error === undefined || isNetworkError(error)) {
      if (error === undefined) return 'The download failed. Try again.';
      return kind === 'folder'
        ? 'The download was interrupted before it finished. The folder may be too large or the connection too slow. Try a sub-folder.'
        : 'The download was interrupted before it finished. Check your connection and try again.';
    }
    return 'The download failed. Try again.';
  }
  const code = field(body, 'code');
  if (status === 413 && code === 'archive_too_large') {
    const message = tooLarge(body);
    if (message) return message;
  }
  if (status === 429 && code === 'archive_busy') return busy(body, retryAfter, kind);
  if (status === 410) return 'This archive has expired. Prepare it again.';
  if (status === 409 && code === 'archive_not_ready') {
    return 'This archive is still being prepared. Download it when it is ready.';
  }
  if (status === 401) return 'Your session has expired. Sign in again, then retry the download.';
  if (status === 403) return `You don't have access to download this ${kind}.`;
  if (status === 404) return `This ${kind} no longer exists. Refresh the list and try again.`;
  if (status === 503 && kind === 'archive') {
    return 'Archives cannot be prepared right now. Try again later.';
  }
  if (status >= 500) {
    return kind === 'file'
      ? 'The server could not send the file. Try again later.'
      : 'The server could not prepare the archive. Try again later.';
  }
  const detail = field(body, 'detail');
  if (typeof detail === 'string' && detail.trim() && !/failed to fetch/i.test(detail)) return detail;
  return 'The download failed. Try again.';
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
export function describeArchiveJobFailure(errorCode: string | null | undefined): string {
  switch (errorCode) {
    case 'archive_too_large':
      return 'The folder grew past the limits of an archive while it was prepared. Prepare a sub-folder instead.';
    case 'folder_not_found':
      return 'The folder was moved or deleted before its archive was ready.';
    case 'read_failed':
      return 'A file of the folder could not be read. Try again later.';
    case 'interrupted':
      return 'The server restarted while the archive was prepared. Prepare it again.';
    case 'storage_failed':
      return 'The archive could not be stored. Try again later.';
    default:
      return 'The archive could not be prepared. Try again later.';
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
