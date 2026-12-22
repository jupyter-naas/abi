// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fakeApi, freshFeatureCache } from '@/lib/feature-list-cache.testkit';
import { mount, type Mounted } from '@/lib/testing/mount';

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }));
vi.mock('next/navigation', () => ({
  usePathname: () => '/workspace/ws-1/code/repos',
  useRouter: () => nav,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ workspaceId: 'ws-1' }),
}));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { useCodeStore } from '@/stores/code';
import ReposIndexPage from './page';

const repo = (repo_id: string, description = '') => ({
  repo_id,
  name: repo_id.split('/')[1],
  default_branch: 'main',
  description,
  private: true,
  empty: false,
  updated_at: null,
});

let answer: () => Response | Promise<Response>;
let mounted: Mounted | null = null;
const open = async (locale?: 'fr') => {
  mounted = await mount(ReposIndexPage, {}, locale ? { locale } : {});
  await mounted.flush();
  return mounted.host;
};
const badge = (host: HTMLElement) => host.querySelector('h2')?.nextElementSibling?.textContent;
const listed = (host: HTMLElement) => [...host.querySelectorAll('[data-repo]')].map((r) => r.getAttribute('data-repo'));

beforeEach(() => {
  nav.push.mockClear();
  answer = () => Response.json([repo('abi/web'), repo('abi/pipelines', 'Nightly jobs')]);
  fakeApi(({ path }) => (path === '/api/coding-environments/repos' ? (answer() as Response) : undefined));
  freshFeatureCache();
  useCodeStore.setState({ repos: [], reposFor: '', reposLoaded: false, reposError: null, searchQuery: '' });
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

describe('the All repositories page', () => {
  it('heads with the title, how many, what they are and New repository', async () => {
    const host = await open();
    expect(host.querySelector('h2')?.textContent).toBe('Repositories');
    expect(badge(host)).toBe('2 repositories');
    expect(host.textContent).toContain('Git repositories of this workspace');
    const create = host.querySelector('[data-action="new-repository"]');
    expect(create?.textContent).toBe('New repository');
    await mounted!.click(create);
    expect(nav.push).toHaveBeenCalledWith('/workspace/ws-1/code/new');
  });

  it('counts one repository, in French too', async () => {
    answer = () => Response.json([repo('abi/web')]);
    expect(badge(await open())).toBe('1 repository');
    await mounted!.unmount();
    expect(badge(await open('fr'))).toBe('1 dépôt');
  });

  it('has no search of its own: the sidebar’s narrows the list, not the count', async () => {
    const host = await open();
    expect(host.querySelector('input')).toBeNull();
    await act(async () => useCodeStore.getState().setSearchQuery('nightly'));
    expect(listed(host)).toEqual(['abi/pipelines']);
    expect(badge(host)).toBe('2 repositories');
    await act(async () => useCodeStore.getState().setSearchQuery('nothing'));
    expect(host.textContent).toContain('No repository matches');
  });

  it('shows no count until the list is read, then says when there is none', async () => {
    let resolve: (response: Response) => void = () => undefined;
    answer = () => new Promise<Response>((done) => (resolve = done));
    const host = await open();
    expect(badge(host)).toBeUndefined();
    expect(host.querySelector('[aria-busy="true"]')).not.toBeNull();
    await act(async () => resolve(Response.json([])));
    await mounted!.flush();
    expect(badge(host)).toBe('0 repositories');
    expect(host.textContent).toContain('No repositories yet');
  });

  it('says why the read failed, without a count nor an empty list', async () => {
    answer = () => new Response('{}', { status: 502 });
    const host = await open();
    expect(host.querySelector('[role="alert"]')?.textContent).toBe('Failed to load repositories (502)');
    expect(badge(host)).toBeUndefined();
    expect(host.textContent).not.toContain('No repositories yet');
  });
});
