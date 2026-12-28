// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { codeRepo } from '@/lib/code-repos.testkit';
import { fakeApi, freshFeatureCache, signIn } from '@/lib/feature-list-cache.testkit';
import { clearResources } from '@/lib/resource-cache';
import { stubMatchMedia } from '@/lib/testing/match-media';
import { mount, type Mounted } from '@/lib/testing/mount';

const nav = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  prefetch: vi.fn(),
  path: '/workspace/ws-1/code/repos',
  workspaceId: 'ws-1',
}));
vi.mock('next/navigation', () => ({
  usePathname: () => nav.path,
  useRouter: () => nav,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ workspaceId: nav.workspaceId }),
}));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { useCodeReposStore } from '@/stores/code';
import { CodeSection } from './code-section';

/** What the API answers for each workspace: its repositories, a refusal, or a read held back. */
let answers: Record<string, () => Response | Promise<Response>>;
let api: { calls: string[] };
let mounted: Mounted | null = null;

const render = async (locale?: 'fr') => {
  mounted = await mount(CodeSection, { collapsed: false, detailOnly: true }, locale ? { locale } : {});
};
/** The section once its list is read, or refused. */
const open = async (locale?: 'fr') => {
  await render(locale);
  await mounted!.waitFor(() => {
    const { repos, error } = useCodeReposStore.getState();
    expect(repos ?? error).not.toBeNull();
  });
};
/** The section while its read is held back: the API was asked, nothing came yet. */
const openHeld = async () => {
  await render();
  await mounted!.waitFor(() => expect(api.calls).toHaveLength(1));
};
const query = (selector: string) => mounted!.host.querySelector<HTMLElement>(selector);
const rows = () => [...mounted!.host.querySelectorAll('[data-repo-row]')].map((r) => r.getAttribute('data-repo-row'));

beforeEach(() => {
  stubMatchMedia();
  nav.push.mockClear();
  nav.path = '/workspace/ws-1/code/repos';
  nav.workspaceId = 'ws-1';
  answers = {
    'ws-1': () =>
      Response.json([
        codeRepo('abi/web'),
        codeRepo('abi/website', { private: false }),
        codeRepo('abi/pipelines', { description: 'Nightly billing jobs' }),
      ]),
    'ws-2': () => Response.json([codeRepo('acme/api')]),
  };
  api = fakeApi(({ path, url }) =>
    path === '/api/coding-environments/repos'
      ? answers[url.searchParams.get('workspace_id') ?? '']()
      : undefined,
  );
  freshFeatureCache();
  useCodeReposStore.setState(useCodeReposStore.getInitialState());
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
});

describe('Code in the sidebar', () => {
  it('reads New repository, All repositories, the search, then the repositories', async () => {
    await open();
    const parts = [query('.sidebar-new-item'), query('.shell-sidebar-home'), query('input'), query('[data-repo-row]')];
    expect(parts.every(Boolean)).toBe(true);
    for (let i = 1; i < parts.length; i += 1)
      expect(parts[i - 1]!.compareDocumentPosition(parts[i]!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(parts[0]!.textContent).toBe('New repository');
    expect(parts[1]!.textContent).toBe('All repositories');
    expect(parts[2]!.getAttribute('placeholder')).toBe('Search repositories…');
    expect(rows()).toEqual(['abi/web', 'abi/website', 'abi/pipelines']);
    // The uppercase label is gone.
    expect(mounted!.host.textContent).not.toContain('Repositories');
  });

  it('opens the new repository page, the repositories page and a repository', async () => {
    await open();
    await mounted!.click(query('.sidebar-new-item'));
    expect(nav.push).toHaveBeenLastCalledWith('/workspace/ws-1/code/new');
    expect(query('.shell-sidebar-home')!.getAttribute('href')).toBe('/workspace/ws-1/code/repos');
    expect(query('[data-repo-row="abi/web"]')!.getAttribute('href')).toBe('/workspace/ws-1/code/r/abi/web');
  });

  it('marks All repositories on its page, and only the repository open', async () => {
    await open();
    expect(query('.shell-sidebar-home')!.getAttribute('aria-current')).toBe('page');
    expect(query('[data-repo-row][aria-current]')).toBeNull();
    await mounted!.unmount();

    // `abi/web` is not open because `abi/website` is.
    nav.path = '/workspace/ws-1/code/r/abi/website/pulls';
    await open();
    expect(query('.shell-sidebar-home')!.hasAttribute('aria-current')).toBe(false);
    const current = [...mounted!.host.querySelectorAll('[data-repo-row][aria-current="page"]')];
    expect(current.map((r) => r.getAttribute('data-repo-row'))).toEqual(['abi/website']);
  });

  it('searches the names and the descriptions, and shows them all once cleared', async () => {
    await open();
    await mounted!.type(query('input'), ' WEB abi ');
    expect(rows()).toEqual(['abi/web', 'abi/website']);
    await mounted!.type(query('input'), 'billing');
    expect(rows()).toEqual(['abi/pipelines']);
    await mounted!.type(query('input'), 'nothing');
    expect(rows()).toEqual([]);
    expect(mounted!.host.textContent).toContain('No repository matches');
    await mounted!.type(query('input'), '');
    expect(rows()).toHaveLength(3);
  });

  it('says it is loading, then that there is none, without a search', async () => {
    let answer: (response: Response) => void = () => undefined;
    answers['ws-1'] = () => new Promise<Response>((resolve) => (answer = resolve));
    await openHeld();
    expect(mounted!.host.textContent).toContain('Loading repositories…');
    answer(Response.json([]));
    await mounted!.waitFor(() => expect(mounted!.host.textContent).toContain('No repositories yet'));
    expect(query('input')).toBeNull();
  });

  it('says the read failed rather than that there is none', async () => {
    answers['ws-1'] = () => new Response('{}', { status: 502 });
    await open();
    expect(mounted!.host.textContent).toContain('Failed to load repositories (502)');
    expect(mounted!.host.textContent).not.toContain('No repositories yet');
  });

  it('is in French', async () => {
    await open('fr');
    expect(query('.sidebar-new-item')!.textContent).toBe('Nouveau dépôt');
    expect(query('input')!.getAttribute('placeholder')).toBe('Rechercher des dépôts…');
  });
});

describe('the repositories shared by the sidebar and the page', () => {
  it('never shows another workspace’s, nor keeps its search, even when its answer comes late', async () => {
    let late: (response: Response) => void = () => undefined;
    answers['ws-1'] = () => new Promise<Response>((resolve) => (late = resolve));
    const { fetchRepos } = useCodeReposStore.getState();
    const first = fetchRepos('ws-1');
    useCodeReposStore.getState().setSearchQuery('web');
    await fetchRepos('ws-2');
    expect(useCodeReposStore.getState()).toMatchObject({ workspaceId: 'ws-2', searchQuery: '' });
    late(Response.json([codeRepo('abi/web')]));
    await first;
    expect(useCodeReposStore.getState().repos?.map((r) => r.repo_id)).toEqual(['acme/api']);
  });

  it('keeps the list shown when a later read fails', async () => {
    const { fetchRepos } = useCodeReposStore.getState();
    const clock = freshFeatureCache();
    await fetchRepos('ws-1');
    clock.advance(10 * 60_000);
    answers['ws-1'] = () => new Response('{}', { status: 502 });
    await fetchRepos('ws-1');
    await open();
    expect(rows()).toHaveLength(3);
  });

  it('reads again when the access changes during the read, rather than showing why it was dropped', async () => {
    let first: (response: Response) => void = () => undefined;
    const list = answers['ws-1'];
    answers['ws-1'] = () => new Promise<Response>((resolve) => (first = resolve));
    await openHeld();
    answers['ws-1'] = list;
    await act(async () => {
      clearResources();
      first(Response.json([]));
    });
    await mounted!.waitFor(() => expect(rows()).toHaveLength(3));
  });

  it('shows the list of whoever signs in from another tab', async () => {
    await open();
    answers['ws-1'] = () => Response.json([codeRepo('abi/theirs')]);
    await act(async () => signIn('two'));
    await mounted!.waitFor(() => expect(rows()).toEqual(['abi/theirs']));
  });

  it('asks the API once while the list is fresh', async () => {
    await open();
    await useCodeReposStore.getState().fetchRepos('ws-1');
    expect(api.calls).toEqual(['GET /api/coding-environments/repos?workspace_id=ws-1']);
  });
});
