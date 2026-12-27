import { useEffect, useLayoutEffect } from 'react';

/**
 * `useLayoutEffect` in the browser, so the effect runs before paint; `useEffect` on the server,
 * where layout effects do not run (and React warns about them).
 */
export const useIsomorphicLayoutEffect = typeof window === 'undefined' ? useEffect : useLayoutEffect;
