/**
 * What a scroll over the graph does (#1942): Ctrl (Cmd on a Mac) + scroll zooms, and a trackpad
 * pinch, which browsers send as a wheel with Ctrl; a plain scroll is left to the page.
 */
export function wheelZoomFactor(ev: { ctrlKey: boolean; metaKey: boolean; deltaY: number }): number | null {
  if (!(ev.ctrlKey || ev.metaKey) || ev.deltaY === 0) return null;
  return ev.deltaY < 0 ? 1.1 : 0.9;
}
