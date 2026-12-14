// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { FEATURE_LIST_TTL_MS } from '@/lib/feature-list-cache';
import { FAKE_API, fakeApi, freshFeatureCache, settle, signIn } from '@/lib/feature-list-cache.testkit';
import { peekMarketplaceConfig, peekMarketplaceModules, prefetchMarketplace, readMarketplaceConfig, readMarketplaceModules } from '@/lib/marketplace-lists';
import { authFetch } from '@/stores/auth';
import { peekCodeRepos, prefetchCodeRepos, readCodeRepos } from './code-repos';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

let version = 1;
let api: { calls: string[] };
let clock: { advance: (ms: number) => void };
const reads = (prefix: string) => api.calls.filter((call) => call.startsWith(`GET ${prefix}`));

beforeEach(() => {
  version = 1;
  api = fakeApi(({ method, path, url }) => {
    const ws = url.searchParams.get('workspace_id');
    if (method === 'GET' && path === '/api/coding-environments/repos') return Response.json([{ repo_id: `${ws}/app-v${version}` }]);
    if (method === 'GET' && path === '/api/modules/') return Response.json({ installed: [], available: [{ name: `${ws} v${version}` }] });
    if (method === 'GET' && path === '/api/modules/config') return Response.json({ config: { title: `${ws}` } });
    return Response.json({ ok: true });
  });
  clock = freshFeatureCache();
});

describe('the Code repositories', () => {
  it('serve a return from memory, each workspace apart, and are read again once old', async () => {
    await readCodeRepos('ws-1');
    await readCodeRepos('ws-2');
    await readCodeRepos('ws-1');
    expect(reads('/api/coding-environments/repos')).toHaveLength(2);
    expect(peekCodeRepos<{ repo_id: string }>('ws-2')?.data).toEqual([{ repo_id: 'ws-2/app-v1' }]);
    clock.advance(FEATURE_LIST_TTL_MS.codeRepos);
    expect(peekCodeRepos('ws-1')?.fresh).toBe(false);
    await readCodeRepos('ws-1');
    expect(reads('/api/coding-environments/repos')).toHaveLength(3);
  });

  it("are read live by a repository's pages (force), callers at once sharing the request", async () => {
    await readCodeRepos('ws-1');
    await Promise.all([readCodeRepos('ws-1', { force: true }), readCodeRepos('ws-1', { force: true })]);
    expect(reads('/api/coding-environments/repos')).toHaveLength(2);
  });

  it('are dropped by a repository created and by the default repository changing, not by a branch', async () => {
    await readCodeRepos('ws-1');
    await authFetch(`${FAKE_API}/api/coding-environments/branches`, { method: 'POST', body: '{}' });
    expect(peekCodeRepos('ws-1')).not.toBeNull();
    await authFetch(`${FAKE_API}/api/coding-environments/repos`, { method: 'POST', body: '{}' });
    expect(peekCodeRepos('ws-1')).toBeNull();
    await readCodeRepos('ws-1');
    await authFetch(`${FAKE_API}/api/coding-environments/default-repo`, { method: 'PUT', body: '{}' });
    expect(peekCodeRepos('ws-1')).toBeNull();
  });

  it('are forgotten on a session change and warmed by a rail prefetch', async () => {
    prefetchCodeRepos('ws-1');
    await settle();
    await readCodeRepos('ws-1');
    expect(reads('/api/coding-environments/repos')).toHaveLength(1);
    signIn('two');
    await settle();
    expect(peekCodeRepos('ws-1')).toBeNull();
  });
});

describe('the Marketplace lists', () => {
  it('serve a return from memory and are dropped by a module change', async () => {
    await Promise.all([readMarketplaceModules('ws-1'), readMarketplaceConfig('ws-1')]);
    await Promise.all([readMarketplaceModules('ws-1'), readMarketplaceConfig('ws-1')]);
    expect(reads('/api/modules/?')).toHaveLength(1);
    expect(reads('/api/modules/config')).toHaveLength(1);
    expect(peekMarketplaceConfig<{ config: { title: string } }>('ws-1')?.data.config.title).toBe('ws-1');

    await authFetch(`${FAKE_API}/api/modules/demo/install`, { method: 'POST' });
    expect(peekMarketplaceModules('ws-1')).toBeNull();
    expect(peekMarketplaceConfig('ws-1')).toBeNull();
  });

  it('hold each workspace apart, are forgotten on a session change, and warmed by a prefetch', async () => {
    prefetchMarketplace('ws-1');
    await settle();
    expect(peekMarketplaceModules('ws-1')?.fresh).toBe(true);
    expect(peekMarketplaceModules('ws-2')).toBeNull();
    signIn('two');
    await settle();
    expect(peekMarketplaceModules('ws-1')).toBeNull();
  });
});
