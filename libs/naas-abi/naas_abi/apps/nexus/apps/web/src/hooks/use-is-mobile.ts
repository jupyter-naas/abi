'use client';

import { useSyncExternalStore } from 'react';
import { BREAKPOINTS, mobileMediaQuery } from '@/lib/breakpoints';

/** The viewport, read now (client only): for an effect that must not act on useIsMobile's first `false`. */
export function isMobileViewport(breakpointPx: number = BREAKPOINTS.tablet): boolean {
  if (typeof window.matchMedia !== 'function') return false;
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
  // jsdom has no matchMedia: treat that as the desktop, like the server snapshot.
  if (typeof window.matchMedia !== 'function') return SERVER_STORE;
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
export function useIsMobile(breakpointPx: number = BREAKPOINTS.tablet): boolean {
  const { subscribe, snapshot } = viewportStore(mobileMediaQuery(breakpointPx));
  return useSyncExternalStore(subscribe, snapshot, serverSnapshot);
}
