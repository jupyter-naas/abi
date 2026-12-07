/**
 * j / k on a Work list: the focus goes to the next or the previous row (`[data-work-row]`)
 * of `root`. From outside the list, j goes to the first row and k to the last.
 */
export const ROW_SELECTOR = '[data-work-row]';

export function moveRowFocus(root: ParentNode | null, delta: 1 | -1, active: Element | null = null): HTMLElement | null {
  if (!root) return null;
  const rows = Array.from(root.querySelectorAll<HTMLElement>(ROW_SELECTOR));
  if (rows.length === 0) return null;
  const from = active ? rows.findIndex((row) => row === active || row.contains(active)) : -1;
  const index = from === -1 ? (delta === 1 ? 0 : rows.length - 1) : Math.min(rows.length - 1, Math.max(0, from + delta));
  const row = rows[index];
  row.focus();
  return row;
}
