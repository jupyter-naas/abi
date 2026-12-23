import type { DragEvent } from 'react';
import { isRtlElement } from '@/i18n/bidi';

/**
 * Whether a drop over a column header or chip lands after it: past its middle toward the end of
 * the line, the right half left to right, the left half right to left (#2241).
 */
export function dropsAfter(event: DragEvent<Element>): boolean {
  const rect = event.currentTarget.getBoundingClientRect();
  return event.clientX > rect.left + rect.width / 2 !== isRtlElement(event.currentTarget);
}
