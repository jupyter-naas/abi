// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FEATURE_LIST_TTL_MS } from '@/lib/feature-list-cache';
import { FAKE_API, fakeApi, freshFeatureCache, settle, signIn } from '@/lib/feature-list-cache.testkit';
import { authFetch } from './auth';
import { prefetchApps, useAppsStore } from './apps';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

let version = 1;
let api: { calls: string[] };
const app = (workspaceId: string) => ({
  app_id: `${workspaceId}-app-v${version}`,
  name: `App of ${workspaceId} v${version}`,
  module_path: 'demo.module',
  app_name: 'demo',
  category: 'tools',
  description: '',
  url: 'https://app.example.org',
  installed: true,
});
const lists = () => api.calls.filter((call) => call.startsWith('GET /api/apps/'));
const names = () => useAppsStore.getState().apps.map((a) => a.name);
let clock: { advance: (ms: number) => void };

beforeEach(() => {
  version = 1;
  api = fakeApi(({ path, url }) =>
    path === '/api/apps/' ? Response.json({ apps: [app(url.searchParams.get('workspace_id') ?? '')] }) : undefined,
  );
  clock = freshFeatureCache();
  useAppsStore.setState({ apps: [], loading: false, workspaceId: null, error: null });
});

describe('the apps list', () => {
  it('is read once for callers at the same time, then served from memory on the next visit', async () => {
    const { fetchApps } = useAppsStore.getState();
    await Promise.all([fetchApps('ws-1'), fetchApps('ws-1')]);
    await fetchApps('ws-1');
    expect(lists()).toHaveLength(1);
    expect(names()).toEqual(['App of ws-1 v1']);
  });

  it('shows the list held for a workspace at once when coming back to it, without a spinner', async () => {
    await useAppsStore.getState().fetchApps('ws-1');
    await useAppsStore.getState().fetchApps('ws-2');
    const back = useAppsStore.getState().fetchApps('ws-1');
    // Synchronously: ws-1's list, not ws-2's, and no loading state.
    expect(useAppsStore.getState()).toMatchObject({ workspaceId: 'ws-1', loading: false });
    expect(names()).toEqual(['App of ws-1 v1']);
    await back;
    expect(lists()).toHaveLength(2);
  });

  it('never shows the list of another workspace while the first read of a workspace runs', async () => {
    await useAppsStore.getState().fetchApps('ws-1');
    const first = useAppsStore.getState().fetchApps('ws-2');
    expect(useAppsStore.getState()).toMatchObject({ workspaceId: 'ws-2', loading: true, apps: [] });
    await first;
    expect(names()).toEqual(['App of ws-2 v1']);
  });

  it('refreshes an old list in the background: the held list stays shown meanwhile', async () => {
    await useAppsStore.getState().fetchApps('ws-1');
    clock.advance(FEATURE_LIST_TTL_MS.apps);
    version = 2;
    const refresh = useAppsStore.getState().fetchApps('ws-1');
    expect(useAppsStore.getState().loading).toBe(false);
    expect(names()).toEqual(['App of ws-1 v1']);
    await refresh;
    expect(names()).toEqual(['App of ws-1 v2']);
    expect(lists()).toHaveLength(2);
  });

  it('reads again after a module change, not after an app token call', async () => {
    await useAppsStore.getState().fetchApps('ws-1');
    await authFetch(`${FAKE_API}/api/apps/sso-token`, { method: 'POST', body: '{}' });
    await useAppsStore.getState().fetchApps('ws-1');
    expect(lists()).toHaveLength(1);

    await authFetch(`${FAKE_API}/api/modules/demo.module/install`, { method: 'POST' });
    version = 2;
    const after = useAppsStore.getState().fetchApps('ws-1');
    // The list shown stays while it is read again.
    expect(names()).toEqual(['App of ws-1 v1']);
    await after;
    expect(names()).toEqual(['App of ws-1 v2']);
    expect(lists()).toHaveLength(2);
  });

  it('forgets everything on a session change', async () => {
    await useAppsStore.getState().fetchApps('ws-1');
    signIn('two');
    await settle();
    expect(useAppsStore.getState()).toMatchObject({ apps: [], workspaceId: null });
    await useAppsStore.getState().fetchApps('ws-1');
    expect(lists()).toHaveLength(2);
  });

  it('is warmed by a prefetch: the page then reads nothing', async () => {
    prefetchApps('ws-1');
    prefetchApps('ws-1');
    await settle();
    await useAppsStore.getState().fetchApps('ws-1');
    expect(lists()).toHaveLength(1);
    expect(names()).toEqual(['App of ws-1 v1']);
  });
});
