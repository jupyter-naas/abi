'use client';

import { useState, type RefObject } from 'react';
import { useIsomorphicLayoutEffect } from '@/hooks/use-isomorphic-layout-effect';

/** Whether a box is at least `width` px wide, as it is on the page now (not the window: a panel is narrow in a wide one). */
export function useWide(box: RefObject<HTMLElement | null>, width: number, ready: boolean): boolean {
  const [wide, setWide] = useState(true);
  useIsomorphicLayoutEffect(() => {
    const node = box.current;
    if (!node) return;
    const measure = () => {
      // A hidden box has no width: what was measured before stays.
      if (node.clientWidth > 0) setWide(node.clientWidth >= width);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [box, width, ready]);
  return wide;
}
