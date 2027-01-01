// @vitest-environment jsdom
/**
 * Rail items are links (#2063): the URL shows on hover, Cmd/Ctrl-click and a middle click open
 * the feature in a new tab, a plain click navigates in the app (with the rail's own logic), and
 * Enter on a focused item does too.
 */
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { stubMatchMedia } from '@/lib/testing/match-media';
import { setLeaveGuard } from '@/lib/leave-guard';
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
vi.mock('@/lib/feature-list-prefetch', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/feature-list-prefetch')>()),
  prefetchSectionData: () => undefined,
}));

import { forgetFeaturePaths } from '@/lib/feature-return-path';
import { useWorkspaceStore, type Workspace } from '@/stores/workspace';
import { Sidebar } from './index';

class NoResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const item = (host: HTMLElement, id: string) => host.querySelector(`[data-nav-id="${id}"]`) as HTMLAnchorElement;

/** A pointer press on the item, as a mouse gives it: down, up, then the click. */
async function press(el: HTMLElement, init: MouseEventInit = {}) {
  let click!: MouseEvent;
  await act(async () => {
    el.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, cancelable: true, button: 0, ...init }));
    el.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, cancelable: true, button: 0, ...init }));
    click = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, detail: 1, ...init });
    el.dispatchEvent(click);
  });
  return click;
}

let mounted: Mounted | null = null;
beforeEach(() => {
  vi.stubGlobal('ResizeObserver', NoResizeObserver);
  stubMatchMedia();
  HTMLElement.prototype.setPointerCapture = () => undefined;
  nav.push.mockClear();
  forgetFeaturePaths();
  useWorkspaceStore.setState({
    currentWorkspaceId: 'ws-1',
    workspaces: [{ id: 'ws-1', name: 'Acme', slug: 'acme', currentUserRole: 'member', featureFlags: {} } as Workspace],
  });
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
  vi.unstubAllGlobals();
});

describe('rail items are links (#2063)', () => {
  it("links each item to its feature's route, not draggable as a link", async () => {
    mounted = await mount(Sidebar, {});
    const datasets = item(mounted.host, 'datasets');
    expect(datasets.tagName).toBe('A');
    expect(datasets.getAttribute('href')).toBe('/workspace/ws-1/datasets');
    expect(datasets.getAttribute('draggable')).toBe('false');
  });

  it('navigates in the app on a plain click, without the browser loading the page', async () => {
    mounted = await mount(Sidebar, {});
    const click = await press(item(mounted.host, 'datasets'));
    expect(nav.push).toHaveBeenCalledWith('/workspace/ws-1/datasets');
    expect(click.defaultPrevented).toBe(true);
  });

  it('leaves Cmd/Ctrl-click to the browser (a new tab), and the rail does not navigate', async () => {
    mounted = await mount(Sidebar, {});
    for (const modifier of [{ metaKey: true }, { ctrlKey: true }]) {
      const click = await press(item(mounted.host, 'datasets'), modifier);
      expect(click.defaultPrevented).toBe(false);
    }
    expect(nav.push).not.toHaveBeenCalled();
  });

  it('ignores a middle button press (the browser opens the link in a new tab)', async () => {
    mounted = await mount(Sidebar, {});
    await act(async () => {
      const el = item(mounted!.host, 'datasets');
      el.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, cancelable: true, button: 1 }));
      el.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, cancelable: true, button: 1 }));
    });
    expect(nav.push).not.toHaveBeenCalled();
  });

  it('navigates on Enter, as a link does', async () => {
    mounted = await mount(Sidebar, {});
    const el = item(mounted.host, 'datasets');
    const click = new MouseEvent('click', { bubbles: true, cancelable: true, detail: 0 });
    await act(async () => void el.dispatchEvent(click));
    expect(nav.push).toHaveBeenCalledWith('/workspace/ws-1/datasets');
    expect(click.defaultPrevented).toBe(true);
  });

  it('keeps its column when the person stays on a page with changes that are not saved', async () => {
    mounted = await mount(Sidebar, {});
    const column = () => useWorkspaceStore.getState().activePanelSection;
    await act(async () => useWorkspaceStore.getState().setActivePanelSection('work'));
    let agreed = () => {};
    const removeGuard = setLeaveGuard((go) => (agreed = go));
    await press(item(mounted.host, 'datasets'));
    expect(nav.push).not.toHaveBeenCalled();
    expect(column()).toBe('work');
    await act(async () => agreed());
    removeGuard();
    expect(nav.push).toHaveBeenCalledWith('/workspace/ws-1/datasets');
    expect(column()).toBe('datasets');
  });

  it('makes Settings, pinned under the list, a link too', async () => {
    mounted = await mount(Sidebar, {});
    const settings = mounted.host.querySelector('a[aria-label="Settings"]') as HTMLAnchorElement;
    // Where a click on it goes (a member's: their account).
    const href = settings.getAttribute('href');
    expect(href).toMatch(/^\//);
    const click = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, detail: 1 });
    await act(async () => void settings.dispatchEvent(click));
    expect(click.defaultPrevented).toBe(true);
    expect(nav.push).toHaveBeenCalledWith(href);
  });
});
