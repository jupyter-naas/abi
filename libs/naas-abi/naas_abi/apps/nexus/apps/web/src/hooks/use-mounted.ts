'use client';

import { useState } from 'react';
import { useIsomorphicLayoutEffect } from './use-isomorphic-layout-effect';

/**
 * False during the server render and the first client render, true after, before the browser
 * paints: what depends on it is drawn in its place from the first frame.
 *
 * Use it before rendering anything read from persisted client state (the auth
 * store rehydrates from localStorage on the client, but the server has none):
 * rendering it on the first pass makes the HTML differ and React throws a
 * hydration error.
 */
export function useMounted(): boolean {
  const [mounted, setMounted] = useState(false);
  useIsomorphicLayoutEffect(() => setMounted(true), []);
  return mounted;
}
