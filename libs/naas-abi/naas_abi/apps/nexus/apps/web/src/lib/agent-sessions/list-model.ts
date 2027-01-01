/** The person's sessions in a workspace, as the sidebar, a repository and the rail show them. */
import { formatter } from '@/i18n/format';
import { msg, translate, type Message } from '@/i18n/message';
import type { SignState } from '@/components/ui/state-sign';
import { formatClock } from '@/lib/agent-logins';
import type { AgentProfile, AgentSession, SessionState } from './types';

export type SessionGroupKey = 'need' | 'work' | 'earlier';

export interface SessionGroup {
  key: SessionGroupKey;
  label: string;
  items: AgentSession[];
}

const GROUP_LABELS: Record<SessionGroupKey, Message> = {
  need: msg('agentSessions.list.groups.need'),
  work: msg('agentSessions.list.groups.work'),
  earlier: msg('agentSessions.list.groups.earlier'),
};

export function groupOf(state: SessionState): SessionGroupKey {
  if (state === 'waiting') return 'need';
  if (state === 'starting' || state === 'running' || state === 'taken_over') return 'work';
  return 'earlier';
}

const byActivity = (a: AgentSession, b: AgentSession) =>
  (Date.parse(b.last_activity_at) || 0) - (Date.parse(a.last_activity_at) || 0);

/** Needs you, At work (`starting`, `running`, `taken_over`), then Earlier (the other states), each newest first. Empty groups go. */
export function groupSessions(sessions: readonly AgentSession[]): SessionGroup[] {
  const groups: SessionGroup[] = (['need', 'work', 'earlier'] as const).map((key) => ({
    key,
    label: translate(GROUP_LABELS[key]),
    items: [],
  }));
  for (const session of sessions) groups.find((g) => g.key === groupOf(session.state))!.items.push(session);
  for (const group of groups) group.items.sort(byActivity);
  return groups.filter((g) => g.items.length > 0);
}

/** What happens in a session, as its list, its page and its repository say it. */
export type Happening =
  | 'question'
  | 'permission'
  | 'waiting'
  | 'starting'
  | 'running'
  | 'terminal'
  | 'usageLimit'
  | 'notStarted'
  | 'turnFailed'
  | 'refused'
  | 'interrupted'
  | 'cut'
  | 'cancelled'
  | 'done'
  | 'ready'
  | 'stopped'
  | 'closed';

/** What `happeningOf` reads of a session, or of the view of its events. */
export type Happens = Pick<AgentSession, 'state' | 'last_stop_reason' | 'usage_wait_until'> & {
  open_requests: readonly { kind: string }[];
};

/**
 * What happens in the session. Its state alone does not say it: after a turn that failed the session is
 * `idle` or `stopped`, as after one that worked. A session stored before the last end was recorded
 * (`last_stop_reason` null) says "Ready" while it is idle, as before.
 */
export function happeningOf({ state, last_stop_reason: end, usage_wait_until: until, open_requests: open }: Happens): Happening {
  switch (state) {
    case 'waiting': {
      const kind = open.find((request) => request.kind !== 'access')?.kind;
      return kind === 'question' || kind === 'permission' ? kind : 'waiting';
    }
    case 'starting':
    case 'running':
      return state;
    case 'taken_over':
      return 'terminal';
    case 'failed':
      return 'notStarted';
    default:
  }
  if (state === 'stopped' && until) return 'usageLimit';
  switch (end) {
    case 'error':
      return 'turnFailed';
    case 'refusal':
      return 'refused';
    case 'interrupted':
      return 'interrupted';
    case 'max_tokens':
    case 'max_turn_requests':
      return 'cut';
    default:
  }
  if (state === 'closed') return 'closed';
  if (end === 'cancelled') return 'cancelled';
  if (state === 'stopped') return 'stopped';
  return end ? 'done' : 'ready';
}

const SIGNS: Record<Happening, SignState> = {
  question: 'need',
  permission: 'need',
  waiting: 'need',
  starting: 'run',
  running: 'run',
  terminal: 'run',
  usageLimit: 'wait',
  notStarted: 'fail',
  turnFailed: 'fail',
  refused: 'fail',
  interrupted: 'wait',
  cut: 'wait',
  cancelled: 'wait',
  done: 'done',
  ready: 'done',
  stopped: 'wait',
  closed: 'done',
};

export const signOf = (happening: Happening): SignState => SIGNS[happening];

const WORDS: Record<Exclude<Happening, 'usageLimit'>, Message> = {
  question: msg('agentSessions.list.happens.question'),
  permission: msg('agentSessions.list.happens.permission'),
  waiting: msg('agentSessions.list.happens.waiting'),
  starting: msg('agentSessions.list.happens.starting'),
  running: msg('agentSessions.list.happens.running'),
  terminal: msg('agentSessions.list.happens.terminal'),
  notStarted: msg('agentSessions.list.happens.notStarted'),
  turnFailed: msg('agentSessions.list.happens.turnFailed'),
  refused: msg('agentSessions.list.happens.refused'),
  interrupted: msg('agentSessions.list.happens.interrupted'),
  cut: msg('agentSessions.list.happens.cut'),
  cancelled: msg('agentSessions.list.happens.cancelled'),
  done: msg('common.done'),
  ready: msg('agentSessions.list.happens.ready'),
  stopped: msg('agentSessions.list.happens.stopped'),
  closed: msg('agentSessions.list.happens.closed'),
};

const SENTENCES: Record<Happening, Message> = {
  question: msg('agentSessions.header.happens.question'),
  permission: msg('agentSessions.header.happens.question'),
  waiting: msg('agentSessions.header.happens.question'),
  starting: msg('agentSessions.header.happens.starting'),
  running: msg('agentSessions.header.happens.running'),
  terminal: msg('agentSessions.header.happens.terminal'),
  usageLimit: msg('agentSessions.header.happens.stopped'),
  notStarted: msg('agentSessions.header.happens.notStarted'),
  turnFailed: msg('agentSessions.header.happens.turnFailed'),
  refused: msg('agentSessions.header.happens.refused'),
  interrupted: msg('agentSessions.header.happens.interrupted'),
  cut: msg('agentSessions.header.happens.cut'),
  cancelled: msg('agentSessions.header.happens.cancelled'),
  done: msg('agentSessions.header.happens.ready'),
  ready: msg('agentSessions.header.happens.ready'),
  stopped: msg('agentSessions.header.happens.stopped'),
  closed: msg('agentSessions.header.happens.closed'),
};

/** The sentences that speak to the owner, for a reader who is another person. */
const FOR_ANOTHER: Partial<Record<Happening, Message>> = {
  question: msg('agentSessions.header.happensElse.question'),
  permission: msg('agentSessions.header.happensElse.question'),
  waiting: msg('agentSessions.header.happensElse.question'),
  terminal: msg('agentSessions.header.happensElse.terminal'),
  done: msg('agentSessions.header.happensElse.ready'),
  ready: msg('agentSessions.header.happensElse.ready'),
};

/** What happens, as a sentence for the page of the session: "The agent waits for your answer." */
export const happensSentence = (happening: Happening, mine: boolean): string =>
  translate((mine ? undefined : FOR_ANOTHER[happening]) ?? SENTENCES[happening]);

/** What happens, in two or three words: "Asks a question", "Turn failed", "Waits until Tue 15:05". */
export function happensWords(session: Happens): string {
  const happening = happeningOf(session);
  if (happening === 'usageLimit') return translate(msg('agentSessions.list.happens.usageLimit', { clock: formatClock(session.usage_wait_until!) }));
  return translate(WORDS[happening]);
}

function startTime(iso: string): string {
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return '';
  return formatter().dateTime(new Date(at), { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

/** The session's title, else its profile's name and its start time. */
export function sessionLabel(session: AgentSession, profiles?: Readonly<Record<string, AgentProfile>>): string {
  if (session.title && session.title.trim()) return session.title.trim();
  const profile = profiles?.[session.profile_id]?.name || session.profile_id;
  const time = startTime(session.created_at);
  return time ? `${profile} · ${time}` : profile;
}

/** The title on the page of the session; its profile's name when it has none. */
export const sessionTitle = (session: AgentSession, profile: string): string => session.title?.trim() || profile;

const TITLE_WORDS = 80;

/** A name for a session from the first words of its text; empty for an empty text. */
export function firstWords(text: string): string {
  const line = text.split('\n').find((each) => each.trim())?.trim().replace(/\s+/g, ' ') ?? '';
  if (line.length <= TITLE_WORDS) return line;
  const cut = line.slice(0, TITLE_WORDS);
  const space = cut.lastIndexOf(' ');
  return `${(space > TITLE_WORDS / 2 ? cut.slice(0, space) : cut).replace(/[\s,;:.]+$/, '')}…`;
}

/** "3", or "50+" when the list has more pages; null when nothing waits. */
export function waitingBadge(count: number, more: boolean): string | null {
  if (count <= 0) return null;
  return more ? `${count}+` : String(count);
}

/**
 * A new read of the first page in the list: its items come first, then each item of the
 * list that it does not have, in its order. A new session pushes an item of the first page
 * past its end: that item stays (a later page of the cursor already read may not have it).
 */
export function mergeFirstPage(current: readonly AgentSession[], first: readonly AgentSession[]): AgentSession[] {
  const ids = new Set(first.map((s) => s.id));
  return [...first, ...current.filter((s) => !ids.has(s.id))];
}

/** The list with `session` in it: its row changes, or it comes first. */
export function upsertSession(current: readonly AgentSession[], session: AgentSession): AgentSession[] {
  const index = current.findIndex((s) => s.id === session.id);
  if (index < 0) return [session, ...current];
  const next = current.slice();
  next[index] = session;
  return next;
}

/** A page of more items after the list: only those it does not have yet. */
export function appendPage(current: readonly AgentSession[], page: readonly AgentSession[]): AgentSession[] {
  const ids = new Set(current.map((s) => s.id));
  return [...current, ...page.filter((s) => !ids.has(s.id))];
}
