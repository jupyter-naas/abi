import type { MouseEvent } from 'react';

const CONTROLS = 'a, button, input, select, textarea, label, [role="menu"], [role="dialog"]';

/**
 * Whether a click on a row means the row: not a link, a button or a field in it, not a menu or a
 * dialog that it opened (a portal's events come here too), and not the end of a text selection.
 */
export function pressesRow(event: MouseEvent<HTMLElement>): boolean {
  const target = event.target as Element;
  if (event.defaultPrevented || !event.currentTarget.contains(target) || target.closest(CONTROLS)) return false;
  return !window.getSelection()?.toString();
}
