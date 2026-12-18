import { beforeEach, describe, expect, it, vi } from 'vitest';

const authFetch = vi.hoisted(() => vi.fn());
vi.mock('./auth', () => ({ authFetch, useAuthStore: { getState: () => ({ view: null }) } }));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'http://api' }));
vi.mock('./workspace', () => ({
  useWorkspaceStore: { getState: () => ({ currentWorkspaceId: 'ws-1' }) },
}));

import { folderStatsCache, type StatsContext } from '@/app/workspace/[workspaceId]/files/lib/folder-stats';
import { useFilesStore } from './files';

const WS: StatsContext = { scope: 'workspace', workspaceId: 'ws-1' };
const ROOT = 'naas_abi/workspace-drive/ws-1';
const KNOWN = { ok: true as const, stats: { file_count: 1, total_bytes: 1, truncated: false, computed_at: '' } };

function answer(body: unknown) {
  return { ok: true, json: async () => body };
}

beforeEach(() => {
  authFetch.mockReset();
  authFetch.mockResolvedValue(answer({ files: [], total: 0 }));
  useFilesStore.setState({ activeSource: 'workspace-files', currentPath: ROOT, files: [] });
  folderStatsCache.invalidate('');
  for (const path of [ROOT, `${ROOT}/docs`, `${ROOT}/docs/a`, `${ROOT}/other`]) {
    folderStatsCache.set(WS, path, KNOWN);
  }
});

describe('the writes of the Files page drop the folder sizes they change (#1786 S3)', () => {
  it('an upload into a folder drops it and its ancestors, not its siblings', async () => {
    authFetch.mockResolvedValueOnce(answer({ path: `${ROOT}/docs/a/new.pdf`, name: 'new.pdf', type: 'file' }));

    await useFilesStore.getState().uploadFile(new File(['x'], 'new.pdf'), 'docs/a');

    expect(folderStatsCache.get(WS, `${ROOT}/docs/a`)).toBeUndefined();
    expect(folderStatsCache.get(WS, `${ROOT}/docs`)).toBeUndefined();
    expect(folderStatsCache.get(WS, ROOT)).toBeUndefined();
    expect(folderStatsCache.get(WS, `${ROOT}/other`)).toBeDefined();
  });

  it('a delete drops the folder, its ancestors and what it held', async () => {
    authFetch.mockResolvedValueOnce(answer({ message: 'Folder deleted', path: `${ROOT}/docs` }));

    await useFilesStore.getState().deleteFile(`${ROOT}/docs`);

    expect(folderStatsCache.get(WS, `${ROOT}/docs`)).toBeUndefined();
    expect(folderStatsCache.get(WS, `${ROOT}/docs/a`)).toBeUndefined();
    expect(folderStatsCache.get(WS, ROOT)).toBeUndefined();
    expect(folderStatsCache.get(WS, `${ROOT}/other`)).toBeDefined();
  });

  it('a move drops both places', async () => {
    authFetch.mockResolvedValueOnce(answer({ path: `${ROOT}/other/a`, name: 'a', type: 'folder' }));

    await useFilesStore.getState().renameFile(`${ROOT}/docs/a`, `${ROOT}/other/a`);

    expect(folderStatsCache.get(WS, `${ROOT}/docs`)).toBeUndefined();
    expect(folderStatsCache.get(WS, `${ROOT}/other`)).toBeUndefined();
  });

  it('a failed write drops nothing', async () => {
    authFetch.mockResolvedValueOnce({ ok: false, json: async () => ({ detail: 'No' }) });

    await useFilesStore.getState().deleteFile(`${ROOT}/docs`);

    expect(folderStatsCache.get(WS, `${ROOT}/docs`)).toBeDefined();
  });
});
