'use client';

import { useScrollEdges } from '@/components/chat/use-scroll-edges';
import './database-view.css';

/**
 * A wide table's horizontal scroller (the database kit's Table view, the Orchestrations tables):
 * the side that hides more columns fades, as a wide chat table does, so a narrow screen shows
 * there is more to swipe. Spread `fadeProps` on the scroller and give it `table-scroll-fade`
 * (database-view.css). `rendered`: the scroller is on the page (it attaches once it is). Off
 * where there is no ResizeObserver (tests): nothing fades, nothing breaks.
 */
export function useTableScrollFade<T extends HTMLElement = HTMLDivElement>(rendered = true) {
  return useScrollEdges<T>(rendered && typeof ResizeObserver !== 'undefined');
}
