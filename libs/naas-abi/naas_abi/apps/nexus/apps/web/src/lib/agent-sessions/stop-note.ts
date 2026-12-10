/**
 * The footer note of a `stopped` session: why its agent stopped, from the `detail` of its last
 * `stopped` status (the runner writes it), and what a new message does then. A session that
 * waits for a usage limit says so first: its header says until when.
 */
import type { SessionView } from './reducer';

export const IDLE_NOTE = 'The agent stopped after a time with no work. A new message starts it again.';

/** The `detail` of the session's last `stopped` status, or null when the view has none. */
export function lastStopDetail(view: SessionView): string | null {
  let found: { seq: number; detail: string | null } | null = null;
  for (const turn of view.turns) {
    for (const item of turn.items) {
      if (item.type === 'status' && item.state === 'stopped' && (found === null || item.seq > found.seq)) {
        found = { seq: item.seq, detail: item.detail };
      }
    }
  }
  return found ? found.detail : null;
}

export function stoppedNote(view: SessionView, usageWaitUntil: string | null | undefined): string {
  if (usageWaitUntil) {
    return 'The agent waits for the usage limit of your logins and continues by itself at the reset. You can also resume it on another credential.';
  }
  const detail = lastStopDetail(view);
  switch (detail) {
    case null:
    case 'idle':
      return IDLE_NOTE;
    case 'usage limit':
      return 'The agent stopped at the usage limit of your logins. A new message starts it again when one of them has room.';
    case 'login removed':
      return 'The agent stopped because its login was removed or got a new token. A new message starts it again on the first credential of your order that has room.';
    case 'login not offered':
      return 'The agent stopped because this workspace no longer offers your own logins. A new message starts it again on a credential that the workspace offers.';
    default:
      return 'The agent stopped. A new message starts it again.';
  }
}
