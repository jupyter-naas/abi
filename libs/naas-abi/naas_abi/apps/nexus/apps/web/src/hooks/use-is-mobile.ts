'use client';

import { useSyncExternalStore } from 'react';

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

type ViewportStore = { subscribe: (onChange: () => void) => () => void; snapshot: () => boolean };

// One media query list per query, shared by every component that asks, with stable
// callbacks: React reads the snapshot on each render and resubscribes when they change.
const stores = new Map<string, ViewportStore>();
const SERVER_STORE: ViewportStore = { subscribe: () => () => undefined, snapshot: serverSnapshot };

function viewportStore(query: string): ViewportStore {
  if (typeof window === 'undefined') return SERVER_STORE;
  let store = stores.get(query);
  if (!store) {
    const list = window.matchMedia(query);
    store = {
      subscribe: (onChange) => {
        list.addEventListener('change', onChange);
        return () => list.removeEventListener('change', onChange);
      },
      snapshot: () => list.matches,
    };
    stores.set(query, store);
  }
  return store;
}

/**
 * True on a phone: below `md`, or a phone in landscape. A component mounted on the
 * client (the workspace shell, which never renders on the server) reads the viewport in
 * its first render, so a phone never paints the desktop tree. A component hydrating
 * server HTML starts `false`, like the server, then re-renders with the viewport.
 */
export function useIsMobile(breakpointPx: number = MOBILE_BREAKPOINT_PX): boolean {
  const { subscribe, snapshot } = viewportStore(mobileMediaQuery(breakpointPx));
  return useSyncExternalStore(subscribe, snapshot, serverSnapshot);
}
