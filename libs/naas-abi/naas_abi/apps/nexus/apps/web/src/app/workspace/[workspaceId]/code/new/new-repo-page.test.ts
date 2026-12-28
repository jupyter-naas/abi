// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { codeRepo } from '@/lib/code-repos.testkit';
import { fakeApi, freshFeatureCache } from '@/lib/feature-list-cache.testkit';
import { mount, type Mounted } from '@/lib/testing/mount';

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }));
vi.mock('next/navigation', () => ({
  usePathname: () => '/workspace/ws-1/code/new',
  useRouter: () => nav,
  useParams: () => ({ workspaceId: 'ws-1' }),
}));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { useCodeReposStore } from '@/stores/code';
import NewRepoPage from './page';

let mounted: Mounted;
beforeEach(() => {
  freshFeatureCache();
  useCodeReposStore.setState(useCodeReposStore.getInitialState());
});
afterEach(async () => {
  await mounted.unmount();
  vi.unstubAllGlobals();
});

it('opens the repository created, which the sidebar then lists', async () => {
  const repos = [codeRepo('abi/web')];
  fakeApi(({ method, path }) => {
    if (path !== '/api/coding-environments/repos') return undefined;
    if (method === 'GET') return Response.json(repos);
    repos.push(codeRepo('abi/api'));
    return Response.json(codeRepo('abi/api'));
  });
  await useCodeReposStore.getState().fetchRepos('ws-1');
  mounted = await mount(NewRepoPage, {});
  await mounted.type(mounted.host.querySelector('input'), 'api');
  await mounted.click([...mounted.host.querySelectorAll('button')].find((b) => b.textContent === 'Create repository') ?? null);
  await mounted.flush();
  expect(nav.push).toHaveBeenCalledWith('/workspace/ws-1/code/r/abi/api');
  expect(useCodeReposStore.getState().repos?.map((r) => r.repo_id)).toEqual(['abi/web', 'abi/api']);
});
