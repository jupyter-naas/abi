// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { codeRepo } from '@/lib/code-repos.testkit';
import { fakeApi, freshFeatureCache } from '@/lib/feature-list-cache.testkit';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('next/navigation', () => ({
  usePathname: () => '/workspace/ws-1/code/r/abi/demo',
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), prefetch: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ workspaceId: 'ws-1', owner: 'abi', repo: 'demo' }),
}));
vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));

import { useCodeStore, useEnsureSelectedRepo } from '@/stores/code';
import RepositoryPage from './page';

const CODE = '/api/coding-environments';
const REFUSED = 'vendor is a submodule: its files are in another repository';
const file = (name: string) => ({ name, path: name, type: 'file', size: 9 });
let asked: { method: string; path: string }[];
let defaultRepo: () => Promise<Response>;
/** What the forge answers for a folder or a file, instead of its content. */
let down: Record<string, string>;
let mounted: Mounted | null = null;

beforeEach(() => {
  asked = [];
  down = {};
  defaultRepo = async () => Response.json({ repo_id: 'abi/monorepo' });
  fakeApi(({ method, path, url }) => {
    asked.push({ method, path });
    const wanted = url.searchParams.get('path') || 'root';
    if (/repo-(contents|file)$/.test(path) && down[wanted]) return Response.json({ detail: down[wanted] }, { status: 502 });
    if (path === `${CODE}/repos`) return Response.json([codeRepo('abi/demo')]);
    if (path === `${CODE}/branches`) return Response.json([{ name: 'main' }]);
    if (path === `${CODE}/repo-commits`) return Response.json([]);
    if (path === `${CODE}/repo-contents`) return Response.json([{ ...file('docs'), type: 'dir' }, file('app.py'), file('vendor'), file('README.md')]);
    if (path === `${CODE}/default-repo`) return defaultRepo();
    if (path !== `${CODE}/repo-file`) return undefined;
    if (wanted === 'README.md') return Response.json({ path: wanted, name: wanted, size: 9, text: 'Read me first', is_binary: false });
    return wanted === 'vendor'
      ? Response.json({ detail: REFUSED }, { status: 422 })
      : Response.json({ path: 'app.py', name: 'app.py', size: 9, text: 'print(42)', is_binary: false });
  });
  freshFeatureCache();
  useCodeStore.setState(useCodeStore.getInitialState());
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

const entry = (name: string) => [...mounted!.host.querySelectorAll('button')].find((b) => b.textContent?.includes(name));
const open = async () => {
  mounted = await mount(RepositoryPage, {});
  await mounted.waitFor(() => expect(entry('app.py')).toBeDefined());
};

describe('the page of a repository', () => {
  it('opens a repository and a file with reads only', async () => {
    await open();
    await mounted!.click(entry('app.py')!);
    await mounted!.waitFor(() => expect(mounted!.host.textContent).toContain('print(42)'));
    expect(asked.filter((r) => r.method !== 'GET')).toEqual([]);
  });

  it('says why a file cannot be shown, until another one opens', async () => {
    await open();
    await mounted!.click(entry('vendor')!);
    await mounted!.waitFor(() => expect(mounted!.host.textContent).toContain(REFUSED));
    await mounted!.click(entry('app.py')!);
    await mounted!.waitFor(() => expect(mounted!.host.textContent).toContain('print(42)'));
    expect(mounted!.host.textContent).not.toContain(REFUSED);
  });
});

describe('Refresh in the footer', () => {
  const refresh = () => act(async () => void window.dispatchEvent(new Event('nexus-code-refresh')));
  const text = () => mounted!.host.textContent;

  it('keeps the folder and its README when the read fails, and says why', async () => {
    await open();
    await mounted!.waitFor(() => expect(text()).toContain('Read me first'));
    for (const failing of ['root', 'README.md']) {
      down = { [failing]: 'The forge does not answer' };
      await refresh();
      await mounted!.waitFor(() => expect(text()).toContain('The forge does not answer'));
      expect(entry('app.py')).toBeDefined();
      expect(text()).toContain('Read me first');
      expect(text()).not.toContain('Empty directory');
      down = {};
      await refresh();
      await mounted!.waitFor(() => expect(text()).not.toContain('The forge does not answer'));
      expect(entry('app.py')).toBeDefined();
    }
  });

  it('shows no file of another folder under a folder that cannot be read', async () => {
    await open();
    down = { docs: 'The forge does not answer' };
    await mounted!.click(entry('docs')!);
    await mounted!.waitFor(() => expect(text()).toContain('The forge does not answer'));
    expect(entry('app.py')).toBeUndefined();
    expect(text()).not.toContain('Read me first');
    expect(text()).not.toContain('Empty directory');
  });
});

describe('the default repository', () => {
  const Ensure = () => (useEnsureSelectedRepo('ws-1'), null);

  it('is selected when nothing is', async () => {
    mounted = await mount(Ensure, {});
    await mounted.waitFor(() => expect(useCodeStore.getState().selectedRepoId).toBe('abi/monorepo'));
  });

  it('does not replace a repository opened before the answer', async () => {
    let answer: (r: Response) => void = () => undefined;
    defaultRepo = () => new Promise((done) => (answer = done));
    mounted = await mount(Ensure, {});
    await mounted.waitFor(() => expect(asked.some((r) => r.path === `${CODE}/default-repo`)).toBe(true));
    useCodeStore.getState().setSelectedRepoId('abi/demo');
    useCodeStore.getState().setActiveBranch('main');
    answer(Response.json({ repo_id: 'abi/monorepo' }));
    await mounted.waitFor(() => expect(useCodeStore.getState().defaultRepoCheckedFor).toBe('ws-1'));
    expect(useCodeStore.getState()).toMatchObject({ selectedRepoId: 'abi/demo', activeBranch: 'main' });
  });
});
