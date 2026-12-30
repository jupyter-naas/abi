/**
 * Signing out from a page: the page is left once the API has ended the session, not before
 * (`useAuthStore.logout`). When the API could not end it, the person is told that they are still
 * signed in, and stays where they are. While it lasts, a message says that it is under way.
 */

import { dismissToast, toast } from '@/components/ui/toast';
import { msg } from '@/i18n/message';
import { useAuthStore } from '@/stores/auth';

/** An answer this fast needs no word. */
const UNDER_WAY_AFTER_MS = 400;
/** The sign-out the person asked for: a second click waits for it, and is told nothing twice. */
let asking: Promise<boolean> | null = null;

/**
 * Signs out, then runs `leave` (go to the sign-in page), unless the browser is on its way to the
 * identity provider's own sign-out. Whether the session is over. `asked`: the person asked for it;
 * false for a sign-out a page makes by itself, which says nothing when it fails.
 */
export function signOut(leave: () => void, { asked = true }: { asked?: boolean } = {}): Promise<boolean> {
  if (!asked) return end(leave);
  asking ??= endAsked(leave).finally(() => {
    asking = null;
  });
  return asking;
}

async function end(leave: () => void): Promise<boolean> {
  const outcome = await useAuthStore.getState().logout();
  if (outcome === 'ended') leave();
  return outcome !== 'failed';
}

async function endAsked(leave: () => void): Promise<boolean> {
  let said: number | null = null;
  const slow = setTimeout(() => {
    said = toast({ title: msg('shell.signOut.underWay'), duration: 0 });
  }, UNDER_WAY_AFTER_MS);
  try {
    const over = await end(leave);
    if (!over) toast.error(msg('shell.signOut.failed'), msg('shell.signOut.failedDetail'));
    return over;
  } finally {
    clearTimeout(slow);
    if (said !== null) dismissToast(said);
  }
}
