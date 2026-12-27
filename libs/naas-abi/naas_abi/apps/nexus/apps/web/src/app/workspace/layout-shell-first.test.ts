// @vitest-environment jsdom
/**
 * A direct URL shows the shell (rail, header) once the session is known, before the workspaces
 * are read (#2063): the content says it loads, the page renders once they are, and only once.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createElement, type ReactNode } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';

const READY = vi.hoisted(() => ({ ready: false, retrying: false }));
const PAGE = vi.hoisted(() => ({ mounts: 0 }));

vi.mock('next/navigation', () => ({
  usePathname: () => '/workspace/ws-1/search',
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));
vi.mock('@/hooks/use-workspaces-ready', () => ({ useWorkspacesReady: () => READY }));
vi.mock('@/components/shell/workspace-layout', async () => {
  const { createElement } = await import('react');
  return {
    WorkspaceLayout: ({ children }: { children: ReactNode }) => createElement('div', { 'data-shell': '' }, children),
  };
});
vi.mock('@/components/orchestrations/workspace-orchestrations', () => ({
  CurrentWorkspaceOrchestrations: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('@/components/agent-session/workspace-agent-sessions', () => ({
  CurrentWorkspaceAgentSessions: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('@/components/work/workspace-work', () => ({
  CurrentWorkspaceWork: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('@/stores/auth', () => {
  const state = { token: 'session' };
  const useAuthStore = Object.assign((select: (s: typeof state) => unknown) => select(state), {
    getState: () => ({ checkAuth: async () => true }),
    persist: { onFinishHydration: () => () => undefined, hasHydrated: () => true },
  });
  return {
    useAuthStore,
    hasSession: () => true,
    selectSession: (s: typeof state) => s.token,
    authFetch: async () => new Response('[]', { status: 200 }),
  };
});

import { WorkspaceShellLayout } from './workspace-shell-layout';
import { useWorkspaceStore } from '@/stores/workspace';

function Page() {
  PAGE.mounts += 1;
  return createElement('p', { 'data-page': '' }, 'Search');
}
const Shell = () => createElement(WorkspaceShellLayout, null, createElement(Page));

let mounted: Mounted | null = null;
beforeEach(() => {
  READY.ready = false;
  READY.retrying = false;
  PAGE.mounts = 0;
  useWorkspaceStore.setState({ workspaces: [{ id: 'ws-1' } as never] });
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

describe('the workspace shell on a direct URL (#2063)', () => {
  it('shows the shell while the workspaces are read, the content saying so, the page not yet', async () => {
    mounted = await mount(Shell, {});
    await mounted.flush();
    expect(mounted.host.querySelector('[data-platform-loader]')).toBeNull();
    expect(mounted.host.querySelector('[data-shell]')).not.toBeNull();
    expect(mounted.host.querySelector('[data-shell] [role="status"]')?.textContent).toBe('Loading your workspaces…');
    expect(mounted.host.querySelector('[data-page]')).toBeNull();
  });

  it('says the platform is starting while it retries', async () => {
    READY.retrying = true;
    mounted = await mount(Shell, {});
    await mounted.flush();
    expect(mounted.host.querySelector('[data-shell] [role="status"]')?.textContent).toBe('The platform is starting… retrying');
  });

  it('renders the page once the workspaces are read, mounted once', async () => {
    mounted = await mount(Shell, {});
    await mounted.flush();
    READY.ready = true;
    // The store answering re-renders the shell.
    useWorkspaceStore.setState({ workspaces: [{ id: 'ws-1' } as never, { id: 'ws-2' } as never] });
    await mounted.flush();
    expect(mounted.host.querySelector('[data-shell] [data-page]')?.textContent).toBe('Search');
    expect(PAGE.mounts).toBe(1);
  });

  it("takes the workspace the URL names, not the one this browser last used, before they are read", async () => {
    useWorkspaceStore.setState({ currentWorkspaceId: 'ws-other', workspaces: [{ id: 'ws-other' } as never] });
    mounted = await mount(Shell, {});
    await mounted.flush();
    // Its colors and rail links are the URL's workspace's (#2063), never the last used one's.
    expect(useWorkspaceStore.getState().currentWorkspaceId).toBe('ws-1');
  });
});
