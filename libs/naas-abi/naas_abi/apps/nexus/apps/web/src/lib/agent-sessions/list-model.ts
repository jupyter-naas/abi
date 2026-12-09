/** The person's sessions in a workspace, as the sidebar and the rail show them. */
import { timeAgo } from '@/lib/notifications/inbox-model';
import type { AgentProfile, AgentSession, SessionState } from './types';

export type SessionGroupKey = 'waiting' | 'running' | 'recent';

export interface SessionGroup {
  key: SessionGroupKey;
  label: string;
  items: AgentSession[];
}

const GROUP_LABELS: Record<SessionGroupKey, string> = {
  waiting: 'Waiting',
  running: 'Running',
  recent: 'Recent',
};

export function groupOf(state: SessionState): SessionGroupKey {
  if (state === 'waiting') return 'waiting';
  if (state === 'starting' || state === 'running' || state === 'taken_over') return 'running';
  return 'recent';
}

const byActivity = (a: AgentSession, b: AgentSession) =>
  (Date.parse(b.last_activity_at) || 0) - (Date.parse(a.last_activity_at) || 0);

/** Waiting, Running (`starting`, `running`, `taken_over`), then Recent (the other states), each newest first. Empty groups go. */
export function groupSessions(sessions: readonly AgentSession[]): SessionGroup[] {
  const groups: SessionGroup[] = (['waiting', 'running', 'recent'] as const).map((key) => ({
    key,
    label: GROUP_LABELS[key],
    items: [],
  }));
  for (const session of sessions) groups.find((g) => g.key === groupOf(session.state))!.items.push(session);
  for (const group of groups) group.items.sort(byActivity);
  return groups.filter((g) => g.items.length > 0);
}

const STATE_LABELS: Record<SessionState, string> = {
  starting: 'Starting',
  idle: 'Ready',
  running: 'Running',
  waiting: 'Waits for you',
  taken_over: 'In the terminal',
  stopped: 'Stopped',
  closed: 'Closed',
  failed: 'Failed',
};

export function stateLabel(state: SessionState | string): string {
  return STATE_LABELS[state as SessionState] ?? state;
}

/** The badge variant of a state (the kit's `Badge`). */
export function stateTone(state: SessionState | string): 'neutral' | 'primary' | 'success' | 'info' | 'destructive' | 'warning' {
  switch (state) {
    case 'waiting':
      return 'warning';
    case 'taken_over':
      return 'primary';
    case 'running':
    case 'starting':
      return 'info';
    case 'idle':
      return 'success';
    case 'failed':
      return 'destructive';
    default:
      return 'neutral';
  }
}

function startTime(iso: string): string {
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return '';
  return new Date(at).toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
}

/** The session's title, else its profile's name and its start time. */
export function sessionLabel(session: AgentSession, profiles?: Readonly<Record<string, AgentProfile>>): string {
  if (session.title && session.title.trim()) return session.title.trim();
  const profile = profiles?.[session.profile_id]?.name || session.profile_id;
  const time = startTime(session.created_at);
  return time ? `${profile} · ${time}` : profile;
}

export function lastActivity(session: AgentSession, now: number = Date.now()): string {
  return timeAgo(session.last_activity_at, now);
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
