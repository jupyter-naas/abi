'use client';

import { useSyncExternalStore } from 'react';
import { MEDIA, type ViewportSize } from '@/lib/breakpoints';

export type Viewport = {
  size: ViewportSize;
  /** The mobile shell's viewport (`useIsMobile`): a phone either way up. */
  mobile: boolean;
  /** A touch screen: fields at 16 px, 40 px targets, no hover. */
  coarse: boolean;
  landscape: boolean;
};

/** What the server renders, and the first client render: the desktop, as `useIsMobile` does. */
const SERVER: Viewport = { size: 'desktop', mobile: false, coarse: false, landscape: true };

let lists: MediaQueryList[] | null = null;
let last: Viewport = SERVER;

/** The media query lists, made once (client only). */
function mediaLists(): MediaQueryList[] {
  lists ??= [MEDIA.phone, MEDIA.tablet, MEDIA.mobile, MEDIA.coarse, MEDIA.landscape].map((query) =>
    window.matchMedia(query)
  );
  return lists;
}

/**
 * The viewport, read now (client only): for an effect or a handler that must not act on the
 * hook's first, server-like render (the desktop).
 */
export function readViewport(): Viewport {
  const [phone, tablet, mobile, coarse, landscape] = mediaLists().map((list) => list.matches);
  const size: ViewportSize = phone ? 'phone' : tablet ? 'tablet' : 'desktop';
  // The same object while nothing changed: useSyncExternalStore compares snapshots by identity.
  if (last.size !== size || last.mobile !== mobile || last.coarse !== coarse || last.landscape !== landscape) {
    last = { size, mobile, coarse, landscape };
  }
  return last;
}

function subscribe(onChange: () => void): () => void {
  mediaLists().forEach((list) => list.addEventListener('change', onChange));
  return () => mediaLists().forEach((list) => list.removeEventListener('change', onChange));
}

/**
 * The viewport's size class (`phone` < 768, `tablet` 768-1023, `desktop` ≥ 1024), whether it is
 * a touch screen, and its orientation. Read from the same media queries as the CSS, so JS and
 * CSS switch at the same pixel. SSR-safe: the server and hydration see the desktop.
 */
export function useViewport(): Viewport {
  return useSyncExternalStore(subscribe, readViewport, () => SERVER);
}
