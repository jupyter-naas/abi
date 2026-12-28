'use client';

import { useEffect, useRef, useState } from 'react';
import { suggestionRowNavState } from '@/lib/suggestion-row';

type ScrollEdges = { canPrev: boolean; canNext: boolean };

/**
 * Whether a horizontal scroller hides content before or after what it shows,
 * kept up to date on scroll and resize: drives the kit's edge fade (`scroll-fade`,
 * app/globals.css) of a wide table or a chip row. Spread `fadeProps` on the scroller.
 * `active` is false while the scroller is not rendered, so it attaches once it is. Off
 * where there is no ResizeObserver (tests): nothing fades, nothing breaks.
 */
export function useScrollEdges<T extends HTMLElement>(active = true) {
  const ref = useRef<T>(null);
  const [edges, setEdges] = useState<ScrollEdges>({ canPrev: false, canNext: false });

  useEffect(() => {
    const el = ref.current;
    if (!active || !el || typeof ResizeObserver === 'undefined') return;
    const update = () => {
      const { canPrev, canNext } = suggestionRowNavState(el.scrollLeft, el.clientWidth, el.scrollWidth);
      setEdges((prev) => (prev.canPrev === canPrev && prev.canNext === canNext ? prev : { canPrev, canNext }));
    };
    update();
    el.addEventListener('scroll', update, { passive: true });
    const observer = new ResizeObserver(update);
    observer.observe(el);
    if (el.firstElementChild) observer.observe(el.firstElementChild);
    return () => {
      el.removeEventListener('scroll', update);
      observer.disconnect();
    };
  }, [active]);

  return {
    ref,
    fadeProps: {
      'data-fade-start': edges.canPrev || undefined,
      'data-fade-end': edges.canNext || undefined,
    },
  };
}
