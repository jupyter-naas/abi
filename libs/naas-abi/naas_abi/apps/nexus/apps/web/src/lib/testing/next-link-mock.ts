import { createElement, type ReactNode } from 'react';

/**
 * The `next/link` module as a plain anchor, for tests that render pages outside the Next.js router.
 * `vi.mock` is hoisted above the imports, so the factory loads this file when it runs:
 *
 *   vi.mock('next/link', async () => (await import('@/lib/testing/next-link-mock')).nextLinkMock());
 */
export function nextLinkMock() {
  return {
    default: ({ href, children, ...rest }: { href: string; children?: ReactNode }) =>
      createElement('a', { href, ...rest }, children),
  };
}
