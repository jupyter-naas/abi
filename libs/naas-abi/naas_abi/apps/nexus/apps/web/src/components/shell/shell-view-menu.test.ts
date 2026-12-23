// @vitest-environment jsdom
import { act, createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';

vi.mock('next/link', async () => (await import('@/lib/testing/next-link-mock')).nextLinkMock());
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: () => undefined, replace: () => undefined }),
  usePathname: () => '/workspace/ws-1/files',
}));
vi.mock('@/hooks/use-is-mobile', () => ({ useIsMobile: () => false }));
vi.mock('./quick-open', () => ({ QuickOpen: () => null }));

import { Menu, MenuBar, type MenuEntry } from '@/components/ui/menu';
import { useWorkspaceStore } from '@/stores/workspace';
import { Header } from './header';
import { TopNav } from './topnav';
import { TopNavProvider } from './topnav-content';
import { useWithShellViewItems } from './shell-view-menu';

/** A page's menu bar with a View menu of its own (as Files, Sheets, Graph…). */
function PageMenuBar() {
  const items = useWithShellViewItems([{ id: 'grid', label: 'Grid', checked: true }]);
  return createElement(MenuBar, { label: 'Page menus' }, createElement(Menu, { label: 'View', items, testId: 'page-menu-view' }));
}

/** A page's menu bar with File only. */
function FileOnlyMenuBar() {
  const items: MenuEntry[] = [{ id: 'new', label: 'New' }];
  return createElement(MenuBar, { label: 'Page menus' }, createElement(Menu, { label: 'File', items }));
}

function Shell({ nav }: { nav?: 'view' | 'file' }) {
  const page = nav === 'view' ? createElement(PageMenuBar) : nav === 'file' ? createElement(FileOnlyMenuBar) : undefined;
  return createElement(TopNavProvider, null, createElement(Header, { title: 'Files', nav: page }), createElement(TopNav));
}

let mounted: Mounted | null = null;

beforeEach(() => {
  useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1', contextPanelOpen: false, chatLauncherVisible: true });
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.body.innerHTML = '';
});

async function open(trigger: Element | null): Promise<HTMLElement> {
  if (!trigger) throw new Error('no trigger');
  await act(async () => {
    trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
  });
  const menu = document.querySelector<HTMLElement>('[role="menu"]');
  if (!menu) throw new Error('menu did not open');
  return menu;
}

describe('the View menu of every page', () => {
  it('is the shell’s own on a page without a menu bar', async () => {
    mounted = await mount(Shell, {});
    expect(mounted.host.querySelectorAll('[data-testid="shell-menu-view"]')).toHaveLength(1);
  });

  it('is the shell’s own beside a menu bar without View', async () => {
    mounted = await mount(Shell, { nav: 'file' });
    expect(mounted.host.querySelectorAll('[data-testid="shell-menu-view"]')).toHaveLength(1);
  });

  it('is the page’s, with Right panel quick access after its own rows, ticked, turning the chat button off', async () => {
    mounted = await mount(Shell, { nav: 'view' });
    expect(mounted.host.querySelector('[data-testid="shell-menu-view"]')).toBeNull();
    const menu = await open(mounted.host.querySelector('[data-testid="page-menu-view"]'));
    const rows = [...menu.querySelectorAll('[role="menuitemcheckbox"]')].map((row) => row.textContent?.trim());
    expect(rows).toEqual(['Grid', 'Right panel quick access']);
    expect(menu.querySelector('[role="separator"]')).not.toBeNull();
    const row = menu.querySelector('[data-testid="view-menuitem-chat-launcher"]');
    expect(row?.getAttribute('aria-checked')).toBe('true');
    await mounted.click(row);
    expect(useWorkspaceStore.getState().chatLauncherVisible).toBe(false);
  });
});
