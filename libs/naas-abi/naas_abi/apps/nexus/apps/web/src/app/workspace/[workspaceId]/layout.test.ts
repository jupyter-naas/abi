// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

const state = vi.hoisted(() => {
  const replaced: string[] = [];
  return {
    replaced,
    router: {
      replace: (to: string) => replaced.push(to),
      push: () => undefined,
      prefetch: () => undefined,
    },
    workspaces: [
      { id: 'ws-first', name: 'First', currentUserRole: 'owner', featureFlags: {} },
      { id: 'ws-team', name: 'Core team', currentUserRole: 'owner', featureFlags: {} },
    ],
    slugs: { 'core-team': 'ws-team' } as Record<string, string>,
    pendingSlugs: [] as Array<() => void>,
  };
});

vi.mock('next/navigation', () => ({
  useParams: () => ({ workspaceId: 'core-team' }),
  usePathname: () => '/workspace/core-team/ontology',
  useRouter: () => state.router,
}));
vi.mock('@/lib/feature-access', () => ({
  getWorkspaceSwitchPath: ({ targetWorkspaceId }: { targetWorkspaceId: string }) =>
    `/workspace/${targetWorkspaceId}/chat`,
  isWorkspacePathAllowed: () => true,
  pathNeedsAgentCatalog: () => false,
  pathNeedsGraphExport: () => false,
}));
vi.mock('@/components/graph/graph-export-resume', () => ({ GraphExportResume: () => null }));
vi.mock('@/lib/use-web-pass-ready', () => ({ useWebPassReady: () => true }));
vi.mock('@/stores/auth', () => ({
  selectSession: (s: { token: string }) => s.token,
  useAuthStore: (select: (s: { token: string }) => unknown) => select({ token: 'token' }),
  // The slug lookup answers only when the test releases it.
  authFetch: (url: string) =>
    new Promise((resolve) => {
      const id = state.slugs[decodeURIComponent(url.split('/').pop() ?? '')];
      state.pendingSlugs.push(() =>
        resolve(id ? { ok: true, json: async () => ({ id }) } : { ok: false, json: async () => ({}) }),
      );
    }),
}));
vi.mock('@/stores/workspace', () => {
  const store = {
    workspaces: state.workspaces,
    currentWorkspaceId: null,
    setCurrentWorkspace: () => undefined,
    syncWorkspaceConversations: async () => undefined,
    contextPanelOpen: false,
    fetchWorkspaces: async () => undefined,
  };
  const useWorkspaceStore = Object.assign((select: (s: typeof store) => unknown) => select(store), {
    getState: () => store,
  });
  return { useWorkspaceStore };
});

import { createElement } from 'react';
import WorkspaceIdLayout from './layout';

const mounted: Mounted[] = [];
afterEach(async () => {
  for (const m of mounted.splice(0)) await m.unmount().catch(() => undefined);
  state.replaced.length = 0;
  state.pendingSlugs.length = 0;
  state.slugs = { 'core-team': 'ws-team' };
});

async function render(): Promise<Mounted> {
  const m = await mount(WorkspaceIdLayout, { children: createElement('p', null, 'PAGE') });
  mounted.push(m);
  await m.flush();
  return m;
}

async function answerSlugs(m: Mounted): Promise<void> {
  for (const answer of state.pendingSlugs.splice(0)) answer();
  await m.flush();
  await m.flush();
}

describe('a /workspace/<slug>/… URL opens the slug\'s workspace', () => {
  it('goes to the workspace the slug names', async () => {
    const page = await render();
    await answerSlugs(page);
    expect(state.replaced).toEqual(['/workspace/ws-team/ontology']);
  });

  it('stays on that workspace when the layout remounts while the slug resolves (mobile shell)', async () => {
    const first = await render();
    await first.unmount();
    mounted.splice(mounted.indexOf(first), 1);
    const second = await render();
    await answerSlugs(second);
    expect(state.replaced).toEqual(['/workspace/ws-team/ontology']);
  });

  it('falls back to the first workspace for a slug nobody has', async () => {
    state.slugs = {};
    const page = await render();
    await answerSlugs(page);
    expect(state.replaced).toEqual(['/workspace/ws-first/chat']);
  });
});
