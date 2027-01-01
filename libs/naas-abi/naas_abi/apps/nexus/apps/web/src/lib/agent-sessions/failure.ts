/**
 * What failed in a session, in words: a turn, a start, or the agent while nobody asked it anything.
 * The service writes an `error` event, then ends the turn; for a start that failed the event comes
 * before the turn that never ran.
 */
import { msg, translate, type Message } from '@/i18n/message';
import type { SessionView, TimelineItem, TurnView } from './reducer';

export type ErrorItem = Extract<TimelineItem, { type: 'error' }>;

export interface Failure {
  /** The turn it stands after; null for an error between two turns. */
  turnId: string | null;
  error: ErrorItem | null;
  /** The session never started: it is read only. */
  start: boolean;
}

export interface Failures {
  /** The failure at the end of each block of the page, by the block's place. */
  at: ReadonlyMap<number, Failure>;
  /** Items that a failure says already. */
  told: ReadonlySet<number>;
  /** The one that the person can go on from: nothing happened since. */
  last: Failure | null;
}

const lastError = (turn: TurnView | undefined): ErrorItem | null => {
  const item = turn?.items.findLast((each) => each.type !== 'status');
  return item?.type === 'error' ? item : null;
};

/** Nothing but the end of the failure itself. */
const quiet = (turn: TurnView) => turn.id === null && turn.items.every((item) => item.type === 'status');

export function failuresOf(view: Pick<SessionView, 'turns' | 'state'>): Failures {
  const at = new Map<number, Failure>();
  const told = new Set<number>();
  view.turns.forEach((turn, place) => {
    if (turn.end?.stopReason === 'error') {
      const before = view.turns[place - 1];
      const own = lastError(turn);
      // A start that failed: its error stands before the turn that it could not run.
      const error = own ?? (before?.id === null && !at.has(place - 1) ? lastError(before) : null);
      if (error) told.add(error.seq);
      at.set(place, { turnId: turn.id, error, start: false });
    } else if (turn.id === null) {
      const next = view.turns[place + 1];
      const error = lastError(turn);
      if (error && !(next?.end?.stopReason === 'error' && lastError(next) === null)) {
        told.add(error.seq);
        at.set(place, { turnId: null, error, start: false });
      }
    }
  });
  let end = view.turns.length - 1;
  while (end >= 0 && !at.has(end) && quiet(view.turns[end])) end -= 1;
  const last = at.get(end) ?? null;
  if (last && view.state === 'failed') {
    last.start = true;
    for (const turn of view.turns) for (const item of turn.items) if (item.type === 'status' && item.state === 'failed') told.add(item.seq);
  }
  return { at, told, last };
}

const WHY: Record<string, Message> = {
  acp_error: msg('agentSessions.failure.why.program'),
  agent_exit: msg('agentSessions.failure.why.exit'),
  internal_error: msg('agentSessions.failure.why.service'),
  resume_failed: msg('agentSessions.failure.why.start'),
  start_failed: msg('agentSessions.failure.why.start'),
  conversation_lost: msg('agentSessions.failure.why.conversation'),
  usage_limit: msg('agentSessions.failure.why.usage'),
  no_credential: msg('agentSessions.failure.why.login'),
  login_not_usable: msg('agentSessions.failure.why.login'),
  login_not_in_person: msg('agentSessions.failure.why.login'),
  login_not_offered: msg('agentSessions.failure.why.login'),
  login_removed: msg('agentSessions.failure.why.loginRemoved'),
  offer_refused: msg('agentSessions.failure.why.offer'),
  git_identity_not_read: msg('agentSessions.failure.why.start'),
  takeover_failed: msg('agentSessions.failure.why.terminal'),
};

/** What failed, in one line: "The turn failed: the agent stopped". */
export function failureTitle({ turnId, error, start }: Failure): string {
  if (start) return translate(msg('agentSessions.failure.start'));
  const why = error && WHY[error.code] ? translate(WHY[error.code]) : null;
  if (turnId !== null) return why ? translate(msg('agentSessions.failure.turnWhy', { why })) : translate(msg('agentSessions.failure.turn'));
  return why ? why.charAt(0).toLocaleUpperCase() + why.slice(1) : translate(msg('agentSessions.failure.other'));
}

const REASON_LENGTH = 240;

/** The first line of the message is the reason; the rest, and what the program wrote, folds. */
export function failureText(error: ErrorItem | null): { reason: string | null; output: string | null } {
  if (!error) return { reason: null, output: null };
  const message = error.message.trim();
  const first = message.split('\n').find((line) => line.trim())?.trim() ?? '';
  const reason = first.length > REASON_LENGTH ? `${first.slice(0, REASON_LENGTH).trimEnd()}…` : first;
  const output = [first === message && first === reason ? '' : message, error.stderr?.trim() ?? ''].filter(Boolean).join('\n');
  return { reason: reason || null, output: output || null };
}
