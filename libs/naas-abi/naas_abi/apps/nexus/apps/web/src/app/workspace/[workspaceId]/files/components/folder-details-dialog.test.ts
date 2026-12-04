// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const authFetch = vi.hoisted(() => vi.fn());
vi.mock('@/stores/auth', () => ({ authFetch }));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));

import { createFolderStatsCache, type StatsContext } from '../lib/folder-stats';
import { FolderDetailsDialog } from './folder-details-dialog';
import { FolderSizeLabel } from './folder-size';

const WS: StatsContext = { scope: 'workspace', workspaceId: 'ws-1' };
const FOLDER = { name: 'docs', path: 'naas_abi/workspace-drive/ws-1/docs' };

let mounted: Mounted | null = null;

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  authFetch.mockReset();
});

function answer(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

const byTestId = (id: string) => document.body.querySelector(`[data-testid="${id}"]`);

describe('the details of a folder (#1786 S3)', () => {
  it('offers "Calculate size" until it is known, then shows the size and the count', async () => {
    const cache = createFolderStatsCache();
    authFetch.mockResolvedValue(
      answer({
        path: FOLDER.path,
        file_count: 3_410,
        total_bytes: 1.2 * 1024 ** 3,
        truncated: false,
        computed_at: '2026-12-04T15:00:00+00:00',
      }),
    );
    mounted = await mount(FolderDetailsDialog, { folder: FOLDER, context: WS, onClose: () => undefined, cache });

    expect(byTestId('folder-details-size')?.textContent).toBe('—');
    await mounted.click(byTestId('folder-details-calculate'));
    await mounted.flush();

    expect(authFetch.mock.calls[0][0]).toContain(`/api/files/stats/${encodeURIComponent(FOLDER.path)}?`);
    expect(authFetch.mock.calls[0][0]).not.toContain('refresh');
    expect(byTestId('folder-details-size')?.textContent).toBe('1.2 GB');
    expect(byTestId('folder-details-files')?.textContent).toBe('3,410 files');
    expect(byTestId('folder-details-calculate')).toBeNull();
  });

  it('counts again, past the cache, a folder cut short at the limit', async () => {
    const cache = createFolderStatsCache();
    cache.set(WS, FOLDER.path, {
      ok: true,
      stats: { file_count: 10_000, total_bytes: 1024, truncated: true, computed_at: '2026-12-04T15:00:00+00:00' },
    });
    authFetch.mockResolvedValue(answer({ detail: 'Folder not found' }, 404));
    mounted = await mount(FolderDetailsDialog, { folder: FOLDER, context: WS, onClose: () => undefined, cache });

    expect(byTestId('folder-details-files')?.textContent).toBe('more than 10,000 files');
    await mounted.click(byTestId('folder-details-calculate'));
    await mounted.flush();

    expect(authFetch.mock.calls[0][0]).toContain('refresh=true');
    expect(document.body.textContent).toContain('Folder not found');
  });

  it('a row shows a dash until its size is known', async () => {
    mounted = await mount(FolderSizeLabel, { path: FOLDER.path, context: WS, batcher: null });

    expect(byTestId('folder-size')?.textContent).toBe('—');
    expect(byTestId('folder-size')?.getAttribute('title')).toBe('Loading size…');
  });
});
