import { describe, expect, it } from 'vitest';

import { describeDownloadError, downloadBlob, formatDownloadBytes } from './download-errors';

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
    expect(formatDownloadBytes(1536)).toBe('1.5 KB');
    expect(formatDownloadBytes(12)).toBe('12 B');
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
    expect(result).toEqual({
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
    expect(result).toEqual({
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
    expect(result).toEqual({
      ok: false,
      message: 'The server could not prepare the archive. Try again later.',
    });
  });
});
