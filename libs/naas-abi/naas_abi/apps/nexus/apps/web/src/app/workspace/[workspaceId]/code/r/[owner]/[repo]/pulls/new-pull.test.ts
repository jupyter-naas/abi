// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { newPullPath } from '@/lib/code-routes';
import RepoPullsPage from './page';

const world = vi.hoisted(() => ({ search: '', branches: [] as string[], posted: [] as unknown[], opened: [] as string[] }));
vi.mock('next/navigation', () => ({
  useParams: () => ({ workspaceId: 'w1', owner: 'acme', repo: 'app' }),
  useSearchParams: () => new URLSearchParams(world.search),
  useRouter: () => ({ push: (path: string) => world.opened.push(path) }),
}));
vi.mock('@/stores/auth', () => ({
  authFetch: async (url: string, init?: RequestInit) => {
    const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
    if (init?.method === 'POST') {
      world.posted.push(JSON.parse(String(init.body)));
      return json({ number: 4 });
    }
    return json(url.includes('/branches?') ? world.branches.map((name) => ({ name, protected: false })) : []);
  },
}));
vi.mock('@/lib/code-repos', () => ({
  readCodeRepos: async () => new Response(JSON.stringify([{ repo_id: 'acme/app', default_branch: 'trunk' }])),
}));

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  world.posted = [];
  world.opened = [];
});

async function page(path: string, branches: string[]) {
  world.search = path.split('?')[1] ?? '';
  world.branches = branches;
  mounted = await mount(RepoPullsPage, {});
  await mounted.flush();
  await mounted.flush();
  return mounted.host;
}

describe('a new pull request from the address', () => {
  it('is filled in: one click creates it', async () => {
    const host = await page(newPullPath('w1', 'acme/app', { source: 'agent/a', target: 'dev', title: 'Fix it' }), ['main', 'dev', 'agent/a']);
    const create = [...host.querySelectorAll('button')].find((b) => b.textContent === 'Create pull request')!;
    expect(create.disabled).toBe(false);
    await mounted!.click(create);
    await mounted!.waitFor(() => expect(world.opened).toEqual(['/workspace/w1/code/r/acme/app/pulls/4']));
    expect(world.posted).toEqual([expect.objectContaining({ source_branch: 'agent/a', target_branch: 'dev', title: 'Fix it' })]);
  });

  it.each([
    [['trunk', 'agent/a'], undefined],
    [['main', 'trunk', 'agent/a'], undefined],
    [['main', 'trunk', 'agent/a'], 'gone'],
  ])('goes to the default branch: %j, asked for %s', async (branches, target) => {
    const host = await page(newPullPath('w1', 'acme/app', { source: 'agent/a', target, title: 'Fix it' }), branches);
    expect([...host.querySelectorAll('select')].map((s) => s.value)).toEqual(['agent/a', 'trunk']);
  });
});
