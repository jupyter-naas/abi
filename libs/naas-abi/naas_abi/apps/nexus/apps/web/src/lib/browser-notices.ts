/**
 * Browsers report a ResizeObserver whose callbacks resized what it observes as a
 * window error ("ResizeObserver loop completed with undelivered notifications", or
 * "loop limit exceeded"), though nothing failed: the rest is delivered on the next
 * frame. Opening or resizing the chat pane resizes every canvas of the page at once.
 */
export function isBenignBrowserNotice(message: string | null | undefined): boolean {
  return /ResizeObserver loop (completed with undelivered notifications|limit exceeded)/.test(message ?? '');
}
