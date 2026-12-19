import { describe, expect, it } from 'vitest';

import { showsChatLauncher } from './chat-launcher';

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
