'use client';

import { useSyncExternalStore } from 'react';
import { MEDIA, type ViewportSize } from '@/lib/breakpoints';

export type Viewport = {
  size: ViewportSize;
  /** A touch screen: fields at 16 px, 40 px targets, no hover. */
  coarse: boolean;
  landscape: boolean;
};

/** What the server renders, and the first client render: the desktop, as `useIsMobile` does. */
const SERVER: Viewport = { size: 'desktop', coarse: false, landscape: true };

let lists: MediaQueryList[] | null = null;
let last: Viewport = SERVER;

/** The four media query lists, made once (client only). */
function mediaLists(): MediaQueryList[] {
  lists ??= [MEDIA.phone, MEDIA.tablet, MEDIA.coarse, MEDIA.landscape].map((query) => window.matchMedia(query));
  return lists;
}

function read(): Viewport {
  const [phone, tablet, coarse, landscape] = mediaLists().map((list) => list.matches);
  const size: ViewportSize = phone ? 'phone' : tablet ? 'tablet' : 'desktop';
  // The same object while nothing changed: useSyncExternalStore compares snapshots by identity.
  if (last.size !== size || last.coarse !== coarse || last.landscape !== landscape) {
    last = { size, coarse, landscape };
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
  return useSyncExternalStore(subscribe, read, () => SERVER);
}
