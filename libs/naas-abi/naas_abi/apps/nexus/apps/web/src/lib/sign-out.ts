/**
 * Signing out from a page: the page is left once the API has ended the session, not before
 * (`useAuthStore.logout`). When the API could not end it, the person is told that they are still
 * signed in, and stays where they are.
 */

import { toast } from '@/components/ui/toast';
import { msg } from '@/i18n/message';
import { useAuthStore } from '@/stores/auth';

/**
 * Signs out, then runs `leave` (go to the sign-in page), unless the browser is on its way to the
 * identity provider's own sign-out. Whether the session is over. `asked`: the person asked for it;
 * false for a sign-out a page makes by itself, which says nothing when it fails.
 */
export async function signOut(leave: () => void, { asked = true }: { asked?: boolean } = {}): Promise<boolean> {
  const outcome = await useAuthStore.getState().logout();
  if (outcome === 'failed') {
    if (asked) toast.error(msg('shell.signOut.failed'), msg('shell.signOut.failedDetail'));
    return false;
  }
  if (outcome === 'ended') leave();
  return true;
}
