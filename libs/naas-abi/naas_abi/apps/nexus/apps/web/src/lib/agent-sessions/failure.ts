/**
 * What failed in a session, in words: a turn, a start, or the agent while nobody asked it anything.
 * The service writes an `error` event, then ends the turn; for a start that failed the event comes
 * before the turn that never ran.
 */
import { msg, translate, type Message } from '@/i18n/message';
import type { SessionView, TimelineItem, TurnView } from './reducer';

export type ErrorItem = Extract<TimelineItem, { type: 'error' }>;
export type UserItem = Extract<TimelineItem, { type: 'user' }>;

export interface Failure {
  /** The turn it stands after; null for an error between two turns. */
  turnId: string | null;
  error: ErrorItem | null;
  /** The session never started: it is read only. */
  start: boolean;
  /** The message that the agent never got: its turn ended before the agent had it. */
  lost: UserItem | null;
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

/** A start that failed, and a login or a setting that was refused: no agent ran the turn. */
const NO_AGENT: ReadonlySet<string> = new Set([
  'resume_failed',
  'start_failed',
  'conversation_lost',
  'no_credential',
  'login_not_usable',
  'login_not_in_person',
  'login_not_offered',
  'offer_refused',
  'git_identity_not_read',
]);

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
      // The agent wrote nothing, and the error says that the turn came to no agent.
      const unheard = turn.items.every((item) => item.type === 'user' || item.type === 'status' || item === error) && error !== null && (own === null || NO_AGENT.has(error.code));
      const lost = unheard ? turn.items.find((item) => item.type === 'user') : undefined;
      at.set(place, { turnId: turn.id, error, start: false, lost: lost?.type === 'user' ? lost : null });
    } else if (turn.id === null) {
      const next = view.turns[place + 1];
      const error = lastError(turn);
      if (error && !(next?.end?.stopReason === 'error' && lastError(next) === null)) {
        told.add(error.seq);
        at.set(place, { turnId: null, error, start: false, lost: null });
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

/** The agent had the turn, and a message lets it go on from there. */
const GOES_ON: ReadonlySet<string> = new Set(['acp_error', 'agent_exit', 'internal_error', 'usage_limit']);

/**
 * The way on from a failure. `continue`: the agent had the turn. `again`: it never got the message, which
 * can go to it once more. `new`: nothing starts this session again. Null: there is nothing to go on with.
 */
export function wayOn({ turnId, error, start, lost }: Failure): 'continue' | 'again' | 'new' | null {
  if (start || error?.code === 'conversation_lost') return 'new';
  if (lost) return lost.truncated ? null : 'again';
  return turnId !== null && (!error || GOES_ON.has(error.code)) ? 'continue' : null;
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
