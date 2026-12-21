// @vitest-environment jsdom
/** The browser bar follows the app's theme, also after Next renders the viewport again (#2115). */
import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, createElement } from 'react';
import { mount, type Mounted } from '@/lib/testing/mount';
import { DARK_BACKGROUND, LIGHT_BACKGROUND } from '@/lib/web-app-manifest';
import { ThemeProvider } from './theme-provider';

let mounted: Mounted | null = null;
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  document.head.innerHTML = '';
  vi.unstubAllGlobals();
});

function themeMeta(color: string) {
  const meta = document.createElement('meta');
  meta.name = 'theme-color';
  meta.content = color;
  document.head.appendChild(meta);
  return meta;
}

describe('ThemeColorSync', () => {
  it("paints the bar in the page's theme, and again when a navigation brings the server's", async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: false,
      media: query,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
      addListener: () => undefined,
      removeListener: () => undefined,
    }));
    const first = themeMeta(LIGHT_BACKGROUND);
    mounted = await mount(() =>
      createElement(ThemeProvider, { attribute: 'class', forcedTheme: 'dark' }, createElement('p', null, 'page')),
    {});
    expect(first.content).toBe(DARK_BACKGROUND);

    first.remove();
    const again = themeMeta(LIGHT_BACKGROUND);
    await act(async () => {
      await Promise.resolve();
    });
    expect(again.content).toBe(DARK_BACKGROUND);
  });
});
