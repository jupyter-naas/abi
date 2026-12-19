// Open layers that take Esc for themselves: dialogs, menus, listboxes, popovers.
const OPEN_LAYER =
  '[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"], dialog[open], ' +
  '[role="menu"], [role="listbox"], [data-radix-popper-content-wrapper]';

const EDITABLE = 'input, textarea, select, [contenteditable]:not([contenteditable="false"])';

/**
 * Whether an Esc is free for the page (leaving Settings, closing a shell drawer): not when
 * something already handled it, when the caller is typing in a field, or when a dialog, menu
 * or popover is open.
 */
export function escapeIsFree(event: KeyboardEvent, doc: Document = document): boolean {
  if (event.key !== 'Escape' || event.defaultPrevented) return false;
  const target = event.target;
  if (target instanceof Element && target.closest(EDITABLE)) return false;
  return !doc.querySelector(OPEN_LAYER);
}
