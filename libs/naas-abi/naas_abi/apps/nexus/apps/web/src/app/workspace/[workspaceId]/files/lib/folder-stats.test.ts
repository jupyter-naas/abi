import { describe, expect, it, vi } from 'vitest';
import {
  MAX_STATS_BATCH,
  calculateFolderSize,
  createFolderStatsBatcher,
  createFolderStatsCache,
  fetchFolderStatsBatch,
  folderDetailsView as folderDetailsView0,
  formatFileCount as formatFileCount0,
  formatFolderSize as formatFolderSize0,
  formatFolderStats as formatFolderStats0,
  statsUrl,
  type FolderStats,
  type FolderStatsResult,
  type StatsContext,
} from './folder-stats';
import { testTranslator } from '@/i18n/testing';
import type { Text } from '@/i18n/message';

const t = testTranslator('en');
/** What a person reads, in English: a message of the catalog translated, the API's words as they are. */
const en = (text: Text | null | undefined) =>
  text == null ? text : typeof text === 'string' ? text : t(text.key as never, text.values as never);

const formatFileCount = (...args: Parameters<typeof formatFileCount0>) => en(formatFileCount0(...args));
const formatFolderSize = (...args: Parameters<typeof formatFolderSize0>) => en(formatFolderSize0(...args));
const formatFolderStats = (...args: Parameters<typeof formatFolderStats0>) => en(formatFolderStats0(...args));
const folderDetailsView = (...args: Parameters<typeof folderDetailsView0>) => {
  const view = folderDetailsView0(...args);
  return { ...view, size: en(view.size), files: en(view.files), ...(view.error ? { error: en(view.error) } : {}) };
};

const WS: StatsContext = { scope: 'workspace', workspaceId: 'ws-1' };
const ROOT = 'naas_abi/workspace-drive/ws-1';

function stats(file_count: number, total_bytes: number, truncated = false): FolderStats {
  return { file_count, total_bytes, truncated, computed_at: '2026-12-04T15:00:00+00:00' };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

/** A batch answer for every path asked, each a folder of one file. */
function answering(calls: string[][]) {
  return async (paths: string[]): Promise<Map<string, FolderStatsResult>> => {
    calls.push(paths);
    return new Map(paths.map((path) => [path, { ok: true, stats: stats(1, 10) } as FolderStatsResult]));
  };
}

async function settle() {
  for (let i = 0; i < 10; i += 1) await Promise.resolve();
}

describe('formatting a folder size', () => {
  it('says the size and the count', () => {
    expect(formatFolderStats(stats(3_410, 1.2 * 1024 ** 3))).toBe('1.2 GB · 3,410 files');
    expect(formatFolderStats(stats(1, 512))).toBe('512 byte · 1 file');
    expect(formatFolderStats(stats(0, 0))).toBe('0 byte · 0 files');
  });

  it('says "more than" when the count stopped at its limit', () => {
    const partial = stats(10_000, 5 * 1024 ** 3, true);
    expect(formatFolderStats(partial)).toBe('more than 10,000 files');
    expect(formatFileCount(partial)).toBe('more than 10,000 files');
    expect(formatFolderSize(partial)).toBe('more than 5 GB');
  });
});

describe('the API', () => {
  it('names the folder, its view and its workspace', () => {
    expect(statsUrl(`${ROOT}/docs`, WS)).toBe(
      `/api/files/stats/${encodeURIComponent(`${ROOT}/docs`)}?workspace_id=ws-1&scope=workspace`,
    );
    expect(statsUrl('', { scope: 'my_drive', workspaceId: 'ws-1' }, true)).toBe(
      '/api/files/stats/?scope=my_drive&refresh=true',
    );
  });

  it('answers each path of a batch on its own', async () => {
    const fetcher = vi.fn(async () =>
      json({
        results: [
          { path: 'a', stats: stats(2, 20), error: null },
          { path: 'b', stats: null, error: { status: 403, detail: 'You do not have permission to do this' } },
        ],
      }),
    );

    const results = await fetchFolderStatsBatch(['a', 'b'], WS, fetcher);

    const [url, init] = fetcher.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/files/stats');
    expect(JSON.parse(init.body as string)).toEqual({ paths: ['a', 'b'], workspace_id: 'ws-1', scope: 'workspace' });
    expect(results.get('a')).toEqual({ ok: true, stats: stats(2, 20) });
    expect(results.get('b')).toMatchObject({ ok: false, status: 403 });
  });
});

describe('the cache of folder sizes', () => {
  it('keeps an answer for its TTL', () => {
    let now = 0;
    const cache = createFolderStatsCache({ ttlMs: 1_000, now: () => now });
    cache.set(WS, 'a', { ok: true, stats: stats(1, 1) });

    now = 999;
    expect(cache.get(WS, 'a')?.stats).toEqual(stats(1, 1));
    now = 1_000;
    expect(cache.get(WS, 'a')).toBeUndefined();
  });

  it('is per view: the same path in another workspace is another answer', () => {
    const cache = createFolderStatsCache();
    cache.set(WS, 'a', { ok: true, stats: stats(1, 1) });
    expect(cache.get({ scope: 'workspace', workspaceId: 'ws-2' }, 'a')).toBeUndefined();
  });

  it('drops a written folder, its ancestors and its descendants, in every view', () => {
    const cache = createFolderStatsCache();
    const system: StatsContext = { scope: 'system_drive', workspaceId: 'ws-1' };
    for (const path of ['', ROOT, `${ROOT}/docs`, `${ROOT}/docs/a`, `${ROOT}/docs/a/b`, `${ROOT}/other`]) {
      cache.set(WS, path, { ok: true, stats: stats(1, 1) });
    }
    cache.set(system, `${ROOT}/docs`, { ok: true, stats: stats(1, 1) });
    const listener = vi.fn();
    cache.subscribe(listener);

    cache.invalidate(`${ROOT}/docs/a`);

    for (const path of ['', ROOT, `${ROOT}/docs`, `${ROOT}/docs/a`, `${ROOT}/docs/a/b`]) {
      expect(cache.get(WS, path), path).toBeUndefined();
    }
    expect(cache.get(system, `${ROOT}/docs`)).toBeUndefined();
    expect(cache.get(WS, `${ROOT}/other`)).toBeDefined();
    expect(listener).toHaveBeenCalledTimes(1);
  });

  it('does not take a sibling sharing a prefix for a descendant', () => {
    const cache = createFolderStatsCache();
    cache.set(WS, `${ROOT}/docs2`, { ok: true, stats: stats(1, 1) });
    cache.invalidate(`${ROOT}/docs`);
    expect(cache.get(WS, `${ROOT}/docs2`)).toBeDefined();
  });
});

describe('loading the sizes of the rows', () => {
  it('asks at most 20 folders a call, one call at a time', async () => {
    const calls: string[][] = [];
    let release: () => void = () => {};
    const fetchBatch = vi.fn(async (paths: string[]) => {
      calls.push(paths);
      await new Promise<void>((resolve) => {
        release = resolve;
      });
      return new Map(paths.map((path) => [path, { ok: true, stats: stats(1, 1) } as FolderStatsResult]));
    });
    const cache = createFolderStatsCache();
    const batcher = createFolderStatsBatcher({ context: WS, cache, fetchBatch, schedule: queueMicrotask });

    for (let i = 0; i < 45; i += 1) batcher.request(`f${i}`);
    await settle();
    expect(calls).toHaveLength(1);
    expect(calls[0]).toHaveLength(MAX_STATS_BATCH);
    expect(batcher.inFlight()).toBe(true);

    release();
    await settle();
    expect(calls).toHaveLength(2);
    release();
    await settle();
    expect(calls).toHaveLength(3);
    expect(calls[2]).toHaveLength(5);
    release();
    await settle();
    expect(batcher.inFlight()).toBe(false);
    expect(cache.get(WS, 'f44')?.stats).toEqual(stats(1, 1));
  });

  it('gathers the rows that come into view together into one call', async () => {
    vi.useFakeTimers();
    try {
      const calls: string[][] = [];
      const batcher = createFolderStatsBatcher({
        context: WS,
        cache: createFolderStatsCache(),
        fetchBatch: answering(calls),
      });
      batcher.request('a');
      await settle();
      batcher.request('b');
      expect(calls).toEqual([]);
      await vi.advanceTimersByTimeAsync(50);
      expect(calls).toEqual([['a', 'b']]);
    } finally {
      vi.useRealTimers();
    }
  });

  it('never asks a folder it already knows, or is already asking', async () => {
    const calls: string[][] = [];
    const cache = createFolderStatsCache();
    cache.set(WS, 'known', { ok: true, stats: stats(1, 1) });
    const batcher = createFolderStatsBatcher({ context: WS, cache, fetchBatch: answering(calls), schedule: queueMicrotask });

    batcher.request('known');
    batcher.request('a');
    batcher.request('a');
    await settle();
    batcher.request('a');
    await settle();

    expect(calls).toEqual([['a']]);
  });

  it('asks again for a folder an upload or a delete changed', async () => {
    const calls: string[][] = [];
    const cache = createFolderStatsCache();
    const batcher = createFolderStatsBatcher({ context: WS, cache, fetchBatch: answering(calls), schedule: queueMicrotask });
    batcher.request(`${ROOT}/docs`);
    await settle();

    cache.invalidate(`${ROOT}/docs/uploaded.pdf`); // an upload into the folder
    expect(cache.get(WS, `${ROOT}/docs`)).toBeUndefined();
    batcher.request(`${ROOT}/docs`);
    await settle();
    cache.invalidate(`${ROOT}/docs`); // the folder deleted, or moved
    batcher.request(`${ROOT}/docs`);
    await settle();

    expect(calls).toEqual([[`${ROOT}/docs`], [`${ROOT}/docs`], [`${ROOT}/docs`]]);
  });

  it('keeps a refusal as the answer, and a failed call as a failure of each folder', async () => {
    const cache = createFolderStatsCache();
    const refused = createFolderStatsBatcher({
      context: WS,
      cache,
      schedule: queueMicrotask,
      fetchBatch: async (paths) =>
        new Map(paths.map((path) => [path, { ok: false, status: 403, message: 'No' } as FolderStatsResult])),
    });
    refused.request('secret');
    const broken = createFolderStatsBatcher({
      context: WS,
      cache,
      schedule: queueMicrotask,
      fetchBatch: async () => {
        throw new TypeError('Failed to fetch');
      },
    });
    broken.request('far');
    await settle();

    expect(cache.get(WS, 'secret')).toMatchObject({ stats: null, error: 'No' });
    expect(cache.get(WS, 'far')?.stats).toBeNull();
  });

  it('asks nothing once its view is left', async () => {
    const calls: string[][] = [];
    const batcher = createFolderStatsBatcher({
      context: WS,
      cache: createFolderStatsCache(),
      fetchBatch: answering(calls),
      schedule: queueMicrotask,
    });
    batcher.dispose();
    batcher.request('a');
    await settle();
    expect(calls).toEqual([]);
  });
});

describe('the details of a folder', () => {
  it('offers "Calculate size" until the size is known, and again when it was cut short', () => {
    expect(folderDetailsView(undefined)).toEqual({
      size: '—',
      files: '—',
      action: 'calculate',
      refresh: false,
    });
    const known = folderDetailsView({ stats: stats(3_410, 1.2 * 1024 ** 3), error: null, at: 0 });
    expect(known).toMatchObject({ size: '1.2 GB', files: '3,410 files', action: null });
    const partial = folderDetailsView({ stats: stats(10_000, 1024, true), error: null, at: 0 });
    expect(partial).toMatchObject({ files: 'more than 10,000 files', action: 'calculate', refresh: true });
    const failed = folderDetailsView({ stats: null, error: 'Forbidden', at: 0 });
    expect(failed).toMatchObject({ size: '—', action: 'calculate', error: 'Forbidden' });
  });

  it('"Calculate size" asks the folder and keeps the answer', async () => {
    const cache = createFolderStatsCache();
    const fetcher = vi.fn(async () => json({ path: 'docs', ...stats(7, 70) }));

    const result = await calculateFolderSize('docs', WS, { cache, refresh: true, fetcher });

    expect(result).toEqual({ ok: true, stats: stats(7, 70) });
    expect(fetcher.mock.calls[0][0]).toContain('refresh=true');
    expect(cache.get(WS, 'docs')?.stats).toEqual(stats(7, 70));
  });

  it('"Calculate size" says why it failed', async () => {
    const cache = createFolderStatsCache();
    const fetcher = vi.fn(async () => json({ detail: 'Folder not found' }, 404));

    const result = await calculateFolderSize('gone', WS, { cache, fetcher });

    expect(result).toEqual({ ok: false, status: 404, message: 'Folder not found' });
    expect(cache.get(WS, 'gone')).toMatchObject({ stats: null, error: 'Folder not found' });
  });
});
