// @vitest-environment jsdom
/**
 * The dock in the tablet shell (#2101): compact, its lower items in More, and the feature
 * column a drawer that a navigation closes unless the dock started it.
 */
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MEDIA } from '@/lib/breakpoints';
import { TABLET_DOCK_ITEMS } from '@/lib/shell-columns';
import { stubMatchMedia } from '@/lib/testing/match-media';
import { mount, type Mounted } from '@/lib/testing/mount';

const nav = vi.hoisted(() => ({
  push: vi.fn(),
  replace: vi.fn(),
  prefetch: vi.fn(),
  path: '/workspace/ws-1/chat',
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
vi.mock('@/lib/feature-list-prefetch', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/feature-list-prefetch')>()),
  prefetchSectionData: () => undefined,
}));

import { forgetFeaturePaths } from '@/lib/feature-return-path';
import { DEFAULT_NAV_ORDER } from '@/lib/sidebar-nav';
import { useWorkspaceStore, type Workspace } from '@/stores/workspace';
import { Sidebar } from './index';

class NoResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

/** The route commits: the path moves and the dock renders again. */
async function arrive(path: string) {
  nav.path = path;
  await act(async () => useWorkspaceStore.setState({ sidebarNavOrder: [...DEFAULT_NAV_ORDER] }));
}

let mounted: Mounted | null = null;
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', NoResizeObserver);
  stubMatchMedia([MEDIA.tablet]);
  HTMLElement.prototype.setPointerCapture = () => undefined;
  nav.push.mockClear();
  nav.path = '/workspace/ws-1/chat';
  forgetFeaturePaths();
  useWorkspaceStore.setState({
    currentWorkspaceId: 'ws-1',
    workspaces: [{ id: 'ws-1', name: 'Acme', slug: 'acme', currentUserRole: 'member', featureFlags: {} } as Workspace],
    dockWidth: 200,
    activePanelSection: 'chat',
  });
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
});

describe('the tablet dock (#2101)', () => {
  it('is compact whatever width it was given, and cannot be resized', async () => {
    mounted = await mount(Sidebar, {});
    const dock = mounted.host.querySelector('aside[aria-label="Dock"]') as HTMLElement;
    expect(dock.style.width).toBe('56px');
    expect(mounted.host.querySelector('[data-nav-id="chat"]')?.textContent).toBe('');
    expect(mounted.host.querySelector('[role="separator"]')).toBeNull();
  });

  it(`keeps ${TABLET_DOCK_ITEMS} icons and puts the rest in its More`, async () => {
    mounted = await mount(Sidebar, {});
    expect(mounted.host.querySelectorAll('[data-nav-id]')).toHaveLength(TABLET_DOCK_ITEMS);
    expect(mounted.host.querySelector('[data-testid="dock-more"]')).not.toBeNull();
  });

  it('opens on no drawer: the column a page had stays closed on a first load', async () => {
    mounted = await mount(Sidebar, {});
    expect(useWorkspaceStore.getState().activePanelSection).toBeNull();
  });

  it('keeps the drawer a dock click opened, and closes it on a navigation from elsewhere', async () => {
    mounted = await mount(Sidebar, {});
    const files = mounted.host.querySelector('[data-nav-id="files"]') as HTMLElement;
    await act(async () => {
      files.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, cancelable: true, button: 0 }));
      files.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, cancelable: true, button: 0 }));
    });
    await mounted.flush();
    expect(nav.push).toHaveBeenCalledWith('/workspace/ws-1/files');

    await arrive('/workspace/ws-1/files');
    expect(useWorkspaceStore.getState().activePanelSection).toBe('files');

    await arrive('/workspace/ws-1/files/browse');
    expect(useWorkspaceStore.getState().activePanelSection).toBeNull();
  });
});
