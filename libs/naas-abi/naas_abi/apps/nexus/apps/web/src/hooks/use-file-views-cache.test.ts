// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FEATURE_LIST_TTL_MS } from '@/lib/feature-list-cache';
import { FAKE_API, fakeApi, freshFeatureCache, settle, signIn } from '@/lib/feature-list-cache.testkit';
import { authFetch } from '@/stores/auth';
import { prefetchFileViews, useFileViewsStore } from './use-file-views';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

const view = (id: string) => ({ id, label: id, drive: 'file_system', scope: 'workspace', root: id });
let offered: Record<string, string[]>;
let api: { calls: string[] };
let clock: { advance: (ms: number) => void };
const reads = () => api.calls.filter((call) => call.startsWith('GET /api/files/views'));
const shown = () => useFileViewsStore.getState().views.map((v) => v.id);

beforeEach(() => {
  offered = { 'ws-1': ['workspace_files'], 'ws-2': ['my_files'] };
  api = fakeApi(({ method, path, url }) =>
    method === 'GET' && path === '/api/files/views'
      ? Response.json({ views: (offered[url.searchParams.get('workspace_id') ?? ''] ?? []).map(view) })
      : undefined,
  );
  clock = freshFeatureCache();
  useFileViewsStore.setState({ workspaceId: '', status: 'loading', views: [], pending: null });
});

describe('the Files views on the resource cache', () => {
  it('show the views held for a workspace at once on a return, asking nothing', async () => {
    await useFileViewsStore.getState().load('ws-1');
    await useFileViewsStore.getState().load('ws-2');
    const back = useFileViewsStore.getState().load('ws-1');
    expect(useFileViewsStore.getState()).toMatchObject({ workspaceId: 'ws-1', status: 'ready' });
    expect(shown()).toEqual(['workspace_files']);
    await back;
    expect(reads()).toHaveLength(2);
  });

  it('are read again in the background once old, the held ones shown meanwhile', async () => {
    await useFileViewsStore.getState().load('ws-1');
    clock.advance(FEATURE_LIST_TTL_MS.fileViews);
    offered['ws-1'] = ['workspace_files', 'organization_files'];
    const refresh = useFileViewsStore.getState().load('ws-1');
    expect(useFileViewsStore.getState().status).toBe('ready');
    expect(shown()).toEqual(['workspace_files']);
    await refresh;
    expect(shown()).toEqual(['workspace_files', 'organization_files']);
  });

  it('are read again after an access change', async () => {
    await useFileViewsStore.getState().load('ws-1');
    await authFetch(`${FAKE_API}/api/workspaces/ws-1/offer`, { method: 'PUT', body: '{}' });
    await useFileViewsStore.getState().load('ws-1');
    expect(reads()).toHaveLength(2);
  });

  it('forget everything on a session change', async () => {
    await useFileViewsStore.getState().load('ws-1');
    signIn('two');
    await settle();
    expect(useFileViewsStore.getState()).toMatchObject({ workspaceId: '', views: [] });
    await useFileViewsStore.getState().load('ws-1');
    expect(reads()).toHaveLength(2);
  });

  it('are warmed by a rail prefetch', async () => {
    prefetchFileViews('ws-1');
    await settle();
    await useFileViewsStore.getState().load('ws-1');
    expect(reads()).toHaveLength(1);
    expect(shown()).toEqual(['workspace_files']);
  });
});
