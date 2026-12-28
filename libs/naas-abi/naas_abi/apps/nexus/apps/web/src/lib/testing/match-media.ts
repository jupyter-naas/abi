import { vi } from 'vitest';

/**
 * Give jsdom a `window.matchMedia` (it has none): the queries listed match, every other
 * does not. For components that read the viewport (`useViewport`, `useIsMobile`).
 */
export function stubMatchMedia(matching: readonly string[] = []): void {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: matching.includes(query),
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}
