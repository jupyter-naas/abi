import { isRtlElement } from '@/i18n/bidi';

/**
 * Where a fixed tip or menu starts when it opens beside an anchor, past the anchor's end: its
 * `insetInlineStart`, the anchor's right edge plus `gap` left to right, measured from the page's
 * right edge to the anchor's left edge plus `gap` right to left (#2241). The dock's and the
 * sidebar's tips and menus open this way, into the page. `rect`: the anchor's box, when the caller
 * has measured it already.
 */
export function pastInlineEnd(anchor: Element, gap: number, rect: DOMRect = anchor.getBoundingClientRect()): number {
  return isRtlElement(anchor) ? document.documentElement.clientWidth - rect.left + gap : rect.right + gap;
}
