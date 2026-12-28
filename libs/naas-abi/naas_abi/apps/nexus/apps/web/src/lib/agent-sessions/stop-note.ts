/**
 * The footer note of a `stopped` session: why its agent stopped, from the `detail` of its last
 * `stopped` status (the runner writes it), and what a new message does then. A session that
 * waits for a usage limit says so first: its header says until when.
 */
import { msg, translate } from '@/i18n/message';
import type { SessionView } from './reducer';

export const IDLE_NOTE = msg('agentSessions.stopNote.idle');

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
    return translate(msg('agentSessions.stopNote.usageWait'));
  }
  const detail = lastStopDetail(view);
  switch (detail) {
    case null:
    case 'idle':
      return translate(IDLE_NOTE);
    case 'usage limit':
      return translate(msg('agentSessions.stopNote.usageLimit'));
    case 'login removed':
      return translate(msg('agentSessions.stopNote.loginRemoved'));
    case 'login not offered':
      return translate(msg('agentSessions.stopNote.loginNotOffered'));
    default:
      return translate(msg('agentSessions.stopNote.stopped'));
  }
}
