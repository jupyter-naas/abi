'use client';

import { useCallback, useSyncExternalStore } from 'react';

/** Tailwind `md` breakpoint: below this we use the mobile shell. */
export const MOBILE_BREAKPOINT_PX = 768;

/** Past this height, a touch screen is a phone held sideways, not a tablet. */
export const PHONE_LANDSCAPE_MAX_HEIGHT_PX = 500;

/**
 * The media query of the mobile shell: narrower than ``breakpointPx``, or a phone in
 * landscape (short and touch-first), which is as cramped as a portrait phone.
 */
export function mobileMediaQuery(breakpointPx: number = MOBILE_BREAKPOINT_PX): string {
  return `(max-width: ${breakpointPx - 1}px), (max-height: ${PHONE_LANDSCAPE_MAX_HEIGHT_PX}px) and (pointer: coarse)`;
}

/** The viewport, read now (client only): for an effect that must not act on useIsMobile's first `false`. */
export function isMobileViewport(breakpointPx: number = MOBILE_BREAKPOINT_PX): boolean {
  return window.matchMedia(mobileMediaQuery(breakpointPx)).matches;
}

const serverSnapshot = () => false;

/**
 * True on a phone: below `md`, or a phone in landscape. A component mounted on the
 * client (the workspace shell, which never renders on the server) reads the viewport in
 * its first render, so a phone never paints the desktop tree. A component hydrating
 * server HTML starts `false`, like the server, then re-renders with the viewport.
 */
export function useIsMobile(breakpointPx: number = MOBILE_BREAKPOINT_PX): boolean {
  const query = mobileMediaQuery(breakpointPx);
  const subscribe = useCallback(
    (onChange: () => void) => {
      const mq = window.matchMedia(query);
      mq.addEventListener('change', onChange);
      return () => mq.removeEventListener('change', onChange);
    },
    [query],
  );
  const snapshot = useCallback(() => window.matchMedia(query).matches, [query]);
  return useSyncExternalStore(subscribe, snapshot, serverSnapshot);
}
