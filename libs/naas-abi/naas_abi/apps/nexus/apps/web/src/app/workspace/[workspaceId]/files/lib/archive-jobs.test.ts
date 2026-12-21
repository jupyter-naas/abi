import { describe, expect, it, vi } from 'vitest';

vi.mock('@/stores/auth', () => ({ authFetch: vi.fn() }));

import {
  archiveProgress,
  availableUntil as availableUntil0,
  createArchiveWatcher,
  downloadRow as downloadRow0,
  failedToastText as failedToastText0,
  fetchArchiveJob,
  listArchiveJobs,
  preparingTitle as preparingTitle0,
  prepareArchive as prepareArchive0,
  progressDetail as progressDetail0,
  readyToastText as readyToastText0,
  removeArchiveJob,
  statusLabel as statusLabel0,
  type ArchiveJob,
  type ArchiveOutcome,
} from './archive-jobs';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';

const t = testTranslator('en');
/** What a person reads, in English: a message of the catalog translated, the API's words as they are. */
const en = (text: Text | null | undefined) =>
  text == null ? text : typeof text === 'string' ? text : t(text.key as never, text.values as never);

const preparingTitle = (...args: Parameters<typeof preparingTitle0>) => en(preparingTitle0(...args));
const progressDetail = (...args: Parameters<typeof progressDetail0>) => en(progressDetail0(...args));
const availableUntil = (...args: Parameters<typeof availableUntil0>) => en(availableUntil0(...args));
const statusLabel = (...args: Parameters<typeof statusLabel0>) => en(statusLabel0(...args));
const readyToastText = (...args: Parameters<typeof readyToastText0>) => {
  const said = readyToastText0(...args);
  return { title: en(said.title), detail: en(said.detail) };
};
const failedToastText = (...args: Parameters<typeof failedToastText0>) => {
  const said = failedToastText0(...args);
  return { title: en(said.title), detail: en(said.detail) };
};
const downloadRow = (...args: Parameters<typeof downloadRow0>) => {
  const row = downloadRow0(...args);
  return { ...row, status: en(row.status), note: en(row.note) ?? '' };
};
const prepareArchive = async (...args: Parameters<typeof prepareArchive0>) => {
  const result = await prepareArchive0(...args);
  return result.ok ? result : { ...result, message: en(result.message) };
};

const GB = 1024 ** 3;

function job(fields: Partial<ArchiveJob> = {}): ArchiveJob {
  return {
    id: 'job-1',
    status: 'pending',
    scope: 'workspace',
    workspace_id: 'ws-1',
    path: 'naas_abi/workspace-drive/ws-1/reports',
    filename: 'reports.zip',
    file_count: 12_480,
    total_bytes: 3.2 * GB,
    done_files: 0,
    done_bytes: 0,
    archive_bytes: null,
    error_code: null,
    created_at: '2026-12-04T13:00:00Z',
    started_at: null,
    finished_at: null,
    expires_at: null,
    ...fields,
  };
}

const ready = job({
  status: 'ready',
  done_files: 12_480,
  done_bytes: 3.2 * GB,
  archive_bytes: 1.2 * GB,
  finished_at: '2026-12-04T14:30:00Z',
  expires_at: '2026-12-05T14:30:00Z',
});

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

describe('what is said of a job', () => {
  it('names the folder being prepared by its files and size', () => {
    expect(preparingTitle(job())).toBe('Preparing archive: 12,480 files, 3.2 GB');
    expect(preparingTitle(job({ file_count: 1, total_bytes: 10 }))).toBe('Preparing archive: 1 file, 10 byte');
  });

  it('shows progress by bytes once it runs, none while it waits', () => {
    expect(archiveProgress(job())).toEqual({});
    expect(archiveProgress(job({ status: 'running', done_bytes: GB }))).toEqual({ value: GB, max: 3.2 * GB });
    expect(progressDetail(job())).toBe('Waiting for a free worker…');
    expect(progressDetail(job({ status: 'running', done_files: 1_200, done_bytes: 1.1 * GB }))).toBe(
      '1,200 of 12,480 files · 1.1 GB of 3.2 GB',
    );
  });

  it('says a ready archive with its size and the time it goes', () => {
    expect(readyToastText(ready, 'UTC')).toEqual({
      title: 'Archive “reports.zip” is ready (1.2 GB)',
      detail: 'Available until 14:30 (24 h).',
    });
    expect(readyToastText(ready, 'Europe/Paris').detail).toBe('Available until 15:30 (24 h).');
    expect(availableUntil({ expires_at: '2026-12-05T02:05:00Z', finished_at: null }, 'UTC')).toBe(
      'Available until 02:05.',
    );
  });

  it('says why an archive failed', () => {
    expect(failedToastText(job({ status: 'failed', error_code: 'folder_not_found' }))).toEqual({
      title: 'Archive “reports.zip” could not be prepared',
      detail: 'The folder was moved or deleted before its archive was ready.',
    });
  });

  it('gives each row of My downloads its status, size and action', () => {
    expect(statusLabel(job({ status: 'running', done_bytes: 1.6 * GB }))).toBe('Preparing · 50%');
    expect(downloadRow(ready, 'UTC')).toEqual({
      id: 'job-1',
      name: 'reports.zip',
      status: 'Ready',
      size: '1.2 GB',
      note: 'until 14:30',
      canDownload: true,
      removeLabel: 'remove',
    });
    expect(downloadRow(job())).toMatchObject({ status: 'Waiting', size: '3.2 GB', removeLabel: 'cancel' });
    expect(downloadRow(job({ status: 'failed', error_code: 'read_failed' })).note).toMatch(/could not be read/);
  });
});

describe('the API', () => {
  it('asks for an archive, the scope only when there is one', async () => {
    const fetcher = vi.fn(async () => json(202, job()));
    const asked = await prepareArchive({ path: 'reports', workspaceId: 'ws-1', scope: '' }, fetcher);
    expect(asked).toEqual({ ok: true, job: job() });
    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/files/archives');
    expect(init.method).toBe('POST');
    expect(JSON.parse(String(init.body))).toEqual({ path: 'reports', workspace_id: 'ws-1' });
  });

  it('says why an archive was refused', async () => {
    const busy = { code: 'archive_busy', scope: 'user', in_flight: 2, max_per_user: 2 };
    const refused = await prepareArchive({ path: 'reports', workspaceId: 'ws-1' }, async () => json(429, busy));
    expect(refused.ok).toBe(false);
    if (!refused.ok) {
      expect(refused.message).toMatch(/^You already have archives being prepared \(at most 2\)/);
      expect(refused.failure.status).toBe(429);
    }
    const offline = await prepareArchive({ path: 'reports', workspaceId: 'ws-1' }, async () => {
      throw new TypeError('Failed to fetch');
    });
    expect(offline.ok).toBe(false);
  });

  it('reads one job, the list, and treats a job gone as removed', async () => {
    expect(await fetchArchiveJob('job-1', async () => json(200, ready))).toEqual(ready);
    expect(await fetchArchiveJob('job-1', async () => json(404, { detail: 'Archive not found' }))).toBeNull();
    await expect(fetchArchiveJob('job-1', async () => json(500, {}))).rejects.toThrow();
    expect(await listArchiveJobs(async () => json(200, { archives: [ready] }))).toEqual([ready]);
    expect(await removeArchiveJob('job-1', async () => new Response(null, { status: 204 }))).toEqual({ ok: true });
    expect(await removeArchiveJob('job-1', async () => json(404, {}))).toEqual({ ok: true });
  });
});

describe('the watch of the jobs in flight', () => {
  function harness(jobs: ArchiveJob[][], watched: string[], attended: string[] = []) {
    const timers: (() => void)[] = [];
    const settled: [string, ArchiveOutcome][] = [];
    const list = vi.fn(async () => jobs.shift() ?? []);
    const watcher = createArchiveWatcher({
      list,
      watched: () => watched,
      attended: (id) => attended.includes(id),
      onSettled: (id, outcome) => {
        settled.push([id, outcome]);
        watched.splice(watched.indexOf(id), 1);
      },
      schedule: (run) => timers.push(run),
      cancel: () => timers.splice(0),
    });
    const turn = async () => {
      const run = timers.shift();
      run?.();
      await vi.waitFor(() => expect(list).toHaveBeenCalled());
      await new Promise((resolve) => setTimeout(resolve, 0));
    };
    return { watcher, list, timers, settled, turn };
  }

  it('does not start while nothing is in flight', () => {
    const { watcher, list } = harness([], []);
    watcher.start();
    expect(watcher.running()).toBe(false);
    expect(list).not.toHaveBeenCalled();
  });

  it('asks while a job is in flight, says when it is ready, then stops', async () => {
    const running = job({ status: 'running' });
    const { watcher, list, timers, settled, turn } = harness([[running], [running], [ready]], ['job-1']);
    watcher.start();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(list).toHaveBeenCalledTimes(1);
    expect(timers).toHaveLength(1);
    await turn();
    expect(list).toHaveBeenCalledTimes(2);
    await turn();
    expect(settled).toEqual([['job-1', 'ready']]);
    expect(watcher.running()).toBe(false);
    expect(timers).toHaveLength(0); // no more requests
  });

  it('says a failed job, forgets one cancelled or gone, and leaves one a dialog shows', async () => {
    const failed = job({ id: 'f', status: 'failed', error_code: 'read_failed' });
    const shown = job({ id: 'shown', status: 'ready' });
    const watched = ['f', 'gone', 'shown'];
    const { watcher, settled, timers } = harness([[failed, shown]], watched, ['shown']);
    watcher.start();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(settled).toEqual([
      ['f', 'failed'],
      ['gone', 'gone'],
    ]);
    expect(watched).toEqual(['shown']); // the dialog settles it
    expect(timers).toHaveLength(1);
    watcher.stop();
    expect(watcher.running()).toBe(false);
    expect(timers).toHaveLength(0);
  });

  it('asks again after a failed request', async () => {
    const harnessed = harness([], ['job-1']);
    harnessed.list.mockRejectedValueOnce(new Error('offline'));
    harnessed.watcher.start();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(harnessed.watcher.running()).toBe(true);
    expect(harnessed.timers).toHaveLength(1);
  });
});
