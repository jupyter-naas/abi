// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { useWorkspaceStore } from '@/stores/workspace';
import { ChatLauncher, CORNER_BUTTON_CLASS, showsChatLauncher } from './chat-launcher';

const world = vi.hoisted(() => ({ pathname: '/workspace/ws-1/files' }));
vi.mock('next/navigation', () => ({ usePathname: () => world.pathname }));
vi.mock('@/hooks/use-is-mobile', () => ({ useIsMobile: () => false }));

describe('showsChatLauncher', () => {
  const page = (pathname: string, over: Partial<{ isMobile: boolean; paneOpen: boolean; hidden: boolean }> = {}) =>
    showsChatLauncher({ isMobile: false, paneOpen: false, pathname, ...over });

  it('shows on the pages beside which the Abi pane opens, Home included', () => {
    expect(page('/workspace/ws-1/home')).toBe(true);
    expect(page('/workspace/ws-1/files')).toBe(true);
    expect(page('/workspace/ws-1/graph/explorer')).toBe(true);
  });

  it('hides while the pane is open, on the Chat pages and on a phone', () => {
    expect(page('/workspace/ws-1/home', { paneOpen: true })).toBe(false);
    expect(page('/workspace/ws-1/chat')).toBe(false);
    expect(page('/workspace/ws-1/chat/conv-1')).toBe(false);
    expect(page('/workspace/ws-1/home', { isMobile: true })).toBe(false);
  });

  it('hides everywhere when the person turned it off (View › Right panel quick access)', () => {
    expect(page('/workspace/ws-1/home', { hidden: true })).toBe(false);
    expect(page('/workspace/ws-1/files', { hidden: true })).toBe(false);
  });
});

describe('ChatLauncher preference', () => {
  it('is not on the page while the person hides it, and comes back when they show it', async () => {
    world.pathname = '/workspace/ws-1/files';
    Object.defineProperty(document, 'elementsFromPoint', { configurable: true, value: () => [] });
    useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1', contextPanelOpen: false, chatLauncherVisible: false });
    mounted = await mount(ChatLauncher, {});
    expect(mounted.host.querySelector('[data-testid="chat-launcher"]')).toBeNull();
    await act(async () => useWorkspaceStore.getState().setChatLauncherVisible(true));
    expect(mounted.host.querySelector('[data-testid="chat-launcher"]')).not.toBeNull();
  });
});

let mounted: Mounted | null = null;

afterEach(async () => {
  useWorkspaceStore.setState({ chatLauncherVisible: true });
  await mounted?.unmount();
  mounted = null;
  Reflect.deleteProperty(document, 'elementsFromPoint');
});

describe('ChatLauncher appearance', () => {
  it('uses the themed card, icon, border and hover colors on feature pages', async () => {
    world.pathname = '/workspace/ws-1/files';
    useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1', contextPanelOpen: false });
    Object.defineProperty(document, 'elementsFromPoint', { configurable: true, value: () => [] });
    mounted = await mount(ChatLauncher, {});
    const launcher = mounted.host.querySelector('[data-testid="chat-launcher"]');
    expect(launcher?.className.split(' ')).toEqual(expect.arrayContaining([
      'bg-card', 'text-card-foreground', 'border-border', 'hover:bg-muted',
    ]));
    expect(launcher?.className).not.toContain('bg-white');
  });

  it('keeps the Home desk corner button style', async () => {
    world.pathname = '/workspace/ws-1/home';
    useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1', contextPanelOpen: false });
    mounted = await mount(ChatLauncher, {});
    const launcher = mounted.host.querySelector('[data-testid="chat-launcher"]');
    expect(launcher?.className.split(' ')).toEqual(expect.arrayContaining(CORNER_BUTTON_CLASS.split(' ')));
  });
});

describe('ChatLauncher corner', () => {
  const under = (element: Element) =>
    Object.defineProperty(document, 'elementsFromPoint', { configurable: true, value: () => [element] });
  const bottom = (host: HTMLElement) =>
    (host.querySelector('[data-testid="chat-launcher"]') as HTMLElement | null)?.style.bottom;

  it('moves up above something clickable of the page in its corner', async () => {
    world.pathname = '/workspace/ws-1/files';
    useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1', contextPanelOpen: false });
    under(document.createElement('button'));
    mounted = await mount(ChatLauncher, {});
    expect(bottom(mounted.host)).toBe('80px');
  });

  it('stays in its corner under a tablet drawer and its backdrop', async () => {
    world.pathname = '/workspace/ws-1/tasks';
    useWorkspaceStore.setState({ currentWorkspaceId: 'ws-1', contextPanelOpen: false });
    const backdrop = document.createElement('button');
    backdrop.setAttribute('data-shell-backdrop', '');
    under(backdrop);
    mounted = await mount(ChatLauncher, {});
    expect(bottom(mounted.host)).toBe('16px');

    await mounted.unmount();
    const drawer = document.createElement('section');
    drawer.setAttribute('data-shell-drawer', 'right');
    const link = document.createElement('a');
    drawer.append(link);
    under(link);
    mounted = await mount(ChatLauncher, {});
    expect(bottom(mounted.host)).toBe('16px');
  });
});
