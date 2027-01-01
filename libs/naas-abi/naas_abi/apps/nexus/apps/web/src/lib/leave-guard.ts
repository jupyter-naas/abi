/**
 * Leaving a page with changes that are not saved asks first. The page that has such changes sets the
 * guard (`useLeaveGuard`); whatever goes to another page by code (`router.push` in the shell's menus)
 * asks it with `mayLeave`. The links of the page are caught where the guard is set.
 */
type Ask = (go: () => void) => void;

let ask: Ask | null = null;

/** Sets the guard; returns its removal (it removes only itself). */
export function setLeaveGuard(next: Ask): () => void {
  ask = next;
  return () => {
    if (ask === next) ask = null;
  };
}

/** Goes at once, or when the person agrees to lose their changes. */
export function mayLeave(go: () => void): void {
  if (ask) ask(go);
  else go();
}
