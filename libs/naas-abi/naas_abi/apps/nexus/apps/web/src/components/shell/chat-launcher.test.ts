// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import { useWorkspaceStore } from '@/stores/workspace';
import { ChatLauncher, CORNER_BUTTON_CLASS, showsChatLauncher } from './chat-launcher';

const world = vi.hoisted(() => ({ pathname: '/workspace/ws-1/files' }));
vi.mock('next/navigation', () => ({ usePathname: () => world.pathname }));
vi.mock('@/hooks/use-is-mobile', () => ({ useIsMobile: () => false }));

describe('showsChatLauncher', () => {
  const page = (pathname: string, over: Partial<{ isMobile: boolean; paneOpen: boolean }> = {}) =>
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
});

let mounted: Mounted | null = null;

afterEach(async () => {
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
