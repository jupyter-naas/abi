// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
// The API: the link as GET answers it, and what Publish was sent.
const api = vi.hoisted(() => ({
  link: null as null | Record<string, unknown>,
  calls: [] as string[],
}));
vi.mock('@/stores/auth', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/stores/auth')>()),
  authFetch: async (url: string, init?: RequestInit) => {
    api.calls.push(`${init?.method ?? 'GET'} ${url}`);
    if (url.startsWith('/api/github-link/publish')) {
      return Response.json({
        branch: 'nexus/team',
        url: 'https://github.com/acme/project/tree/nexus/team',
        commit_sha: 'c0ffee',
        pull_request_url: 'https://github.com/acme/project/pull/1',
        target_path: 'src/team',
      });
    }
    return api.link ? Response.json(api.link) : new Response('{}', { status: 403 });
  },
}));

import { currentToasts } from '@/components/ui/toast';
import { PublishToGitHub } from './publish-to-github';

const LINKED = {
  linked: true,
  repo: 'acme/project',
  folder: 'src/team',
  token_set: true,
  code_repo_id: 'abi/team',
};

let mounted: Mounted | null = null;

beforeEach(() => {
  api.link = null;
  api.calls = [];
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

async function open(repoId = 'abi/team') {
  mounted = await mount(PublishToGitHub, { workspaceId: 'ws-1', repoId });
  await mounted.flush();
  return mounted;
}

describe('Publish to GitHub', () => {
  it('is hidden without a linked repository', async () => {
    const m = await open();
    expect(m.host.querySelector('button')).toBeNull();
    api.link = { ...LINKED, linked: false, repo: null, folder: null, token_set: false };
    const again = await open();
    expect(again.host.querySelector('button')).toBeNull();
  });

  it('is hidden on any repository but the workspace Code repository', async () => {
    api.link = LINKED;
    const m = await open('abi/other');
    expect(m.host.querySelector('button')).toBeNull();
  });

  it('opens the draft pull request and says where', async () => {
    api.link = LINKED;
    const m = await open();
    const button = m.host.querySelector('button');
    expect(button?.textContent).toBe('Publish');
    expect(button?.getAttribute('title')).toContain('acme/project');
    await m.click(button);
    await m.flush();
    expect(api.calls).toContain('POST /api/github-link/publish?workspace_id=ws-1');
    const last = currentToasts().at(-1);
    expect(last?.tone).toBe('success');
    expect(last?.action).toBeDefined();
  });
});
