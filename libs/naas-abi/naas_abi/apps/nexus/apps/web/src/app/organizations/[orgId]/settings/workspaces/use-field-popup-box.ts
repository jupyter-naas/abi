import { type RefObject, useLayoutEffect, useState } from 'react';
import { isRtlElement } from '@/i18n/bidi';

export type FieldPopupBox = { top: number; left: number; width: number; maxHeight: number };

/**
 * Where a field's portalled list goes, in screen coordinates: under the field, or above it when
 * there is more room, from the field's start in both directions. Follows the field while open.
 */
export function useFieldPopupBox(
  open: boolean,
  fieldRef: RefObject<HTMLElement | null>,
  popupRef: RefObject<HTMLElement | null>
): FieldPopupBox | null {
  const [box, setBox] = useState<FieldPopupBox | null>(null);

  useLayoutEffect(() => {
    if (!open) return;
    const anchor = fieldRef.current;
    if (!anchor) return;
    const rtl = isRtlElement(anchor);
    function position() {
      const rect = anchor?.getBoundingClientRect();
      if (!rect) return;
      const roomBelow = window.innerHeight - rect.bottom - 12;
      const roomAbove = rect.top - 12;
      const below = roomBelow >= 220 || roomBelow >= roomAbove;
      const maxHeight = Math.max(80, Math.min(448, below ? roomBelow : roomAbove));
      const width = Math.min(Math.max(rect.width, 280), window.innerWidth - 16);
      const start = rtl ? rect.right - width : rect.left;
      setBox({
        top: below ? rect.bottom + 4 : rect.top - maxHeight - 4,
        left: Math.max(8, Math.min(start, window.innerWidth - width - 8)),
        width,
        maxHeight,
      });
    }
    position();
    const observer = new ResizeObserver(position);
    observer.observe(anchor);
    window.addEventListener('resize', position);
    const onScroll = (event: Event) => {
      if (!(event.target instanceof Node) || !popupRef.current?.contains(event.target)) position();
    };
    window.addEventListener('scroll', onScroll, true);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', position);
      window.removeEventListener('scroll', onScroll, true);
    };
  }, [open, fieldRef, popupRef]);

  return box;
}
