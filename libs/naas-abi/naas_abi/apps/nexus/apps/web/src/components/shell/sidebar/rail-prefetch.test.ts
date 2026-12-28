// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { stubMatchMedia } from '@/lib/testing/match-media';
import { mount, type Mounted } from '@/lib/testing/mount';

const nav = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  prefetch: vi.fn(),
  path: '/workspace/ws-1/home',
}));
vi.mock('next/navigation', () => ({
  usePathname: () => nav.path,
  useRouter: () => nav,
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({ workspaceId: 'ws-1' }),
}));
vi.mock('@/components/shell/sidebar/dock-profile', () => ({ DockProfile: () => null }));
vi.mock('@/components/shell/workspace-switcher', () => ({ WorkspaceSwitcher: () => null }));
vi.mock('@/components/shell/sidebar/section-panel', () => ({ prefetchSectionPanel: () => undefined }));
const warmed = vi.hoisted(() => ({ calls: [] as [string, string | null, boolean][] }));
vi.mock('@/lib/feature-list-prefetch', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/feature-list-prefetch')>()),
  prefetchSectionData: (section: string, workspaceId: string | null, allowed: boolean) => {
    warmed.calls.push([section, workspaceId, allowed]);
  },
}));

import { RAIL_HOVER_INTENT_MS } from '@/lib/feature-list-prefetch';
import { forgetFeaturePaths, rememberFeaturePath } from '@/lib/feature-return-path';
import { useWorkspaceStore, type Workspace } from '@/stores/workspace';
import { Sidebar } from './index';

class NoResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

function setWorkspace(featureFlags: Workspace['featureFlags'] = {}) {
  useWorkspaceStore.setState({
    currentWorkspaceId: 'ws-1',
    workspaces: [{ id: 'ws-1', name: 'Acme', slug: 'acme', currentUserRole: 'member', featureFlags } as Workspace],
  });
}

const item = (host: HTMLElement, id: string) => host.querySelector(`[data-nav-id="${id}"]`) as HTMLElement;
const enter = (el: HTMLElement) => act(async () => void el.dispatchEvent(new MouseEvent('pointerover', { bubbles: true })));
const leave = (el: HTMLElement) =>
  act(async () => void el.dispatchEvent(new MouseEvent('pointerout', { bubbles: true, relatedTarget: document.body })));
const wait = (ms: number) => act(async () => void vi.advanceTimersByTime(ms));

let mounted: Mounted | null = null;
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', NoResizeObserver);
  stubMatchMedia();
  nav.prefetch.mockClear();
  warmed.calls = [];
  forgetFeaturePaths();
  setWorkspace();
});
afterEach(async () => {
  vi.useRealTimers();
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
});

describe('the rail prefetch', () => {
  it("prefetches each section's top route at mount, not the route remembered in the tab", async () => {
    rememberFeaturePath('ws-1', 'datasets', '/workspace/ws-1/datasets/finance/invoices');
    mounted = await mount(Sidebar, {});
    const routes = nav.prefetch.mock.calls.map(([path]) => path);
    expect(routes).toContain('/workspace/ws-1/datasets');
    expect(routes).not.toContain('/workspace/ws-1/datasets/finance/invoices');
    // Nothing of the lists is read at mount.
    expect(warmed.calls).toEqual([]);
  });

  it('warms a section once the pointer rests on it, with the remembered route', async () => {
    rememberFeaturePath('ws-1', 'datasets', '/workspace/ws-1/datasets/finance/invoices');
    mounted = await mount(Sidebar, {});
    vi.useFakeTimers();
    await enter(item(mounted.host, 'datasets'));
    expect(nav.prefetch).toHaveBeenLastCalledWith('/workspace/ws-1/datasets/finance/invoices');
    expect(warmed.calls).toEqual([]);
    await wait(RAIL_HOVER_INTENT_MS);
    expect(warmed.calls).toEqual([['datasets', 'ws-1', true]]);
  });

  it('warms nothing for items the pointer only crosses', async () => {
    mounted = await mount(Sidebar, {});
    vi.useFakeTimers();
    for (const id of ['apps', 'files', 'datasets', 'vectors']) {
      const el = item(mounted.host, id);
      await enter(el);
      await wait(RAIL_HOVER_INTENT_MS / 3);
      await leave(el);
    }
    await wait(RAIL_HOVER_INTENT_MS * 2);
    expect(warmed.calls).toEqual([]);
  });

  it('warms at once on keyboard focus', async () => {
    mounted = await mount(Sidebar, {});
    await act(async () => item(mounted!.host, 'vectors').focus());
    expect(warmed.calls).toEqual([['vectors', 'ws-1', true]]);
  });

  it('offers no item, so warms nothing, for a feature the caller may not open', async () => {
    setWorkspace({ datasets: false });
    mounted = await mount(Sidebar, {});
    expect(item(mounted.host, 'datasets')).toBeNull();
  });
});
