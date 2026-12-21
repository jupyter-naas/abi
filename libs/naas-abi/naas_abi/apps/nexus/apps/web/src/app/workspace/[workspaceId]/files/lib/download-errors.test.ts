import { describe, expect, it } from 'vitest';

import {
  canPrepareInBackground,
  describeArchiveJobFailure as failureOf,
  describeDownloadError as describe0,
  downloadBlob as download0,
  formatDownloadBytes,
} from './download-errors';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';

const t = testTranslator('en');
/** What a person reads, in English: a message of the catalog translated, the API's words as they are. */
const en = (text: Text | null | undefined) =>
  text == null ? text : typeof text === 'string' ? text : t(text.key as never, text.values as never);

const describeDownloadError = (...args: Parameters<typeof describe0>) => en(describe0(...args));
const describeArchiveJobFailure = (code: string | null | undefined) => en(failureOf(code));
const downloadBlob = async (...args: Parameters<typeof download0>) => {
  const result = await download0(...args);
  return result.ok ? result : { ...result, message: en(result.message) };
};

const MB = 1024 * 1024;

function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json', ...headers },
  });
}

describe('describeDownloadError', () => {
  it('says how large a folder is, and what the limit is (413)', () => {
    const message = describeDownloadError({
      status: 413,
      body: {
        code: 'archive_too_large',
        file_count: 12_480,
        total_bytes: 3.2 * 1024 * MB,
        max_files: 2_000,
        max_bytes: 500 * MB,
        truncated: false,
      },
    });
    expect(message).toBe(
      'This folder is too large to download at once: 12,480 files, 3.2 GB ' +
        '(limit 2,000 files or 500 MB). Download a sub-folder instead.',
    );
  });

  it('says "more than" when the server stopped counting', () => {
    const base = { code: 'archive_too_large', max_files: 2_000, max_bytes: 500 * MB, truncated: true };
    expect(
      describeDownloadError({ status: 413, body: { ...base, file_count: 2_001, total_bytes: 40 * MB } }),
    ).toBe(
      'This folder is too large to download at once: more than 2,000 files ' +
        '(limit 2,000 files or 500 MB). Download a sub-folder instead.',
    );
    expect(
      describeDownloadError({ status: 413, body: { ...base, file_count: 80, total_bytes: 501 * MB } }),
    ).toBe(
      'This folder is too large to download at once: more than 500 MB ' +
        '(limit 2,000 files or 500 MB). Download a sub-folder instead.',
    );
  });

  it('says a download is already being prepared (429 archive_busy)', () => {
    expect(
      describeDownloadError({ status: 429, body: { code: 'archive_busy', scope: 'user' }, retryAfter: 10 }),
    ).toBe('Another folder download of yours is still being prepared. Wait for it to finish, then try again.');
    expect(
      describeDownloadError({ status: 429, body: { code: 'archive_busy', scope: 'server' }, retryAfter: 10 }),
    ).toBe('Too many folder downloads are being prepared right now. Try again in 10 seconds.');
  });

  it('turns a network failure into a sentence, never "Failed to fetch"', () => {
    const message = describeDownloadError({ error: new TypeError('Failed to fetch') });
    expect(message).toBe(
      'The download was interrupted before it finished. The folder may be too large ' +
        'or the connection too slow. Try a sub-folder.',
    );
    expect(describeDownloadError({ error: new DOMException('aborted', 'AbortError') })).toBe(message);
    expect(describeDownloadError({ error: new TypeError('Failed to fetch') }, 'file')).toBe(
      'The download was interrupted before it finished. Check your connection and try again.',
    );
  });

  it('says what happened for 401, 403, 404 and 5xx', () => {
    expect(describeDownloadError({ status: 401 })).toBe(
      'Your session has expired. Sign in again, then retry the download.',
    );
    expect(describeDownloadError({ status: 403 })).toBe("You don't have access to download this folder.");
    expect(describeDownloadError({ status: 403 }, 'file')).toBe("You don't have access to download this file.");
    expect(describeDownloadError({ status: 404 })).toBe(
      'This folder no longer exists. Refresh the list and try again.',
    );
    expect(describeDownloadError({ status: 502 })).toBe(
      'The server could not prepare the archive. Try again later.',
    );
    expect(describeDownloadError({ status: 500 }, 'file')).toBe(
      'The server could not send the file. Try again later.',
    );
  });

  it("keeps a server's own sentence for another status, never a raw fetch error", () => {
    expect(describeDownloadError({ status: 400, body: { detail: 'Invalid path' } })).toBe('Invalid path');
    expect(describeDownloadError({ status: 400, body: { detail: 'Failed to fetch' } })).toBe(
      'The download failed. Try again.',
    );
    expect(describeDownloadError({})).toBe('The download failed. Try again.');
  });
});

describe('formatDownloadBytes', () => {
  it('reads as the Files page sizes do', () => {
    expect(formatDownloadBytes(500 * MB)).toBe('500 MB');
    expect(formatDownloadBytes(3.2 * 1024 * MB)).toBe('3.2 GB');
    expect(formatDownloadBytes(1536)).toBe('1.5 kB');
    expect(formatDownloadBytes(12)).toBe('12 byte');
  });
});

describe('downloadBlob', () => {
  it('hands back the body of a successful download', async () => {
    const result = await downloadBlob(async () => new Response('zip bytes'), 'folder');
    expect(result.ok).toBe(true);
    if (result.ok) expect(await result.blob.text()).toBe('zip bytes');
  });

  it('reads the 413 body before any byte of a zip', async () => {
    const result = await downloadBlob(
      async () =>
        json(413, {
          detail: 'too large',
          code: 'archive_too_large',
          file_count: 2_001,
          total_bytes: MB,
          max_files: 2_000,
          max_bytes: 500 * MB,
          truncated: true,
        }),
      'folder',
    );
    expect(result).toMatchObject({
      ok: false,
      message:
        'This folder is too large to download at once: more than 2,000 files ' +
        '(limit 2,000 files or 500 MB). Download a sub-folder instead.',
    });
  });

  it('reads Retry-After of a 429', async () => {
    const result = await downloadBlob(
      async () => json(429, { code: 'archive_busy', scope: 'server' }, { 'retry-after': '7' }),
      'folder',
    );
    expect(result).toMatchObject({
      ok: false,
      message: 'Too many folder downloads are being prepared right now. Try again in 7 seconds.',
    });
  });

  it('turns a failed request into the interrupted message', async () => {
    const result = await downloadBlob(async () => {
      throw new TypeError('Failed to fetch');
    }, 'folder');
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.message).toMatch(/^The download was interrupted/);
  });

  it('turns a body cut mid-stream into the interrupted message', async () => {
    const cut = new Response('partial');
    Object.defineProperty(cut, 'blob', {
      value: () => Promise.reject(new TypeError('network error')),
    });
    const result = await downloadBlob(async () => cut, 'folder');
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.message).toMatch(/^The download was interrupted/);
  });

  it('copes with an error body that is not JSON', async () => {
    const result = await downloadBlob(
      async () => new Response('<html>Bad gateway</html>', { status: 502 }),
      'folder',
    );
    expect(result).toMatchObject({
      ok: false,
      message: 'The server could not prepare the archive. Try again later.',
    });
  });
});

describe('a prepared archive (S2)', () => {
  const tooLarge = {
    code: 'archive_too_large',
    file_count: 60_000,
    total_bytes: MB,
    max_files: 50_000,
    max_bytes: 20 * 1024 * MB,
    truncated: true,
  };

  it('offers to prepare a folder too large to download at once, not one past its own limits', () => {
    expect(canPrepareInBackground({ status: 413, body: { ...tooLarge, prepared: false } })).toBe(true);
    expect(canPrepareInBackground({ status: 413, body: tooLarge })).toBe(true); // an older API
    expect(canPrepareInBackground({ status: 413, body: { ...tooLarge, prepared: true } })).toBe(false);
    expect(canPrepareInBackground({ status: 429, body: { code: 'archive_busy' } })).toBe(false);
    expect(canPrepareInBackground({ error: new TypeError('Failed to fetch') })).toBe(false);
  });

  it('says a folder is too large to prepare, with the limits of a prepared archive', () => {
    expect(describeDownloadError({ status: 413, body: { ...tooLarge, prepared: true } }, 'archive')).toBe(
      'This folder is too large to prepare as an archive: more than 50,000 files ' +
        '(limit 50,000 files or 20 GB). Download a sub-folder instead.',
    );
  });

  it('says how many archives a person may have in flight (429)', () => {
    const body = { code: 'archive_busy', scope: 'user', in_flight: 2, max_per_user: 2 };
    expect(describeDownloadError({ status: 429, body, retryAfter: 10 }, 'archive')).toBe(
      'You already have archives being prepared (at most 2). Wait for one to finish, or cancel it in My downloads, then try again.',
    );
  });

  it('words an archive not ready yet, expired, or unavailable', () => {
    expect(
      describeDownloadError({ status: 409, body: { code: 'archive_not_ready', status: 'running' } }, 'archive'),
    ).toBe('This archive is still being prepared. Download it when it is ready.');
    expect(describeDownloadError({ status: 410, body: { code: 'archive_expired' } }, 'archive')).toBe(
      'This archive has expired. Prepare it again.',
    );
    expect(describeDownloadError({ status: 404 }, 'archive')).toBe(
      'This archive no longer exists. Refresh the list and try again.',
    );
    expect(describeDownloadError({ status: 503 }, 'archive')).toBe(
      'Archives cannot be prepared right now. Try again later.',
    );
  });

  it('keeps the failure with its message', async () => {
    const result = await downloadBlob(async () => json(413, { ...tooLarge, prepared: false }), 'folder');
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.failure.status).toBe(413);
      expect(canPrepareInBackground(result.failure)).toBe(true);
    }
  });

  it('says why a job failed, for each code the worker records', () => {
    expect(describeArchiveJobFailure('archive_too_large')).toMatch(/grew past the limits/);
    expect(describeArchiveJobFailure('folder_not_found')).toMatch(/moved or deleted/);
    expect(describeArchiveJobFailure('read_failed')).toMatch(/could not be read/);
    expect(describeArchiveJobFailure('interrupted')).toMatch(/restarted/);
    expect(describeArchiveJobFailure('storage_failed')).toMatch(/could not be stored/);
    expect(describeArchiveJobFailure(null)).toBe('The archive could not be prepared. Try again later.');
  });
});
