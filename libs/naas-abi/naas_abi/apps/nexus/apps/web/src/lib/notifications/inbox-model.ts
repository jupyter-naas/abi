/**
 * The inbox model: the two lists the inbox shows, how pages merge into them, what a
 * read or a close changes locally, and what the bell shows. Pure, no React.
 *
 * "Needs you" holds the open waits, oldest first; "Recent" every other item, newest
 * first. An item is in one list only: the list whose page brought it last.
 */
import { formatter } from '@/i18n/format';
import { msg, translate } from '@/i18n/message';
import type { InboxList, InboxPage, NotificationCounts, NotificationItem } from './api';

export type InboxSection = {
  items: NotificationItem[];
  /** The next page, or null when the last one is loaded. */
  cursor: string | null;
  /** A first page arrived. */
  loaded: boolean;
};

export type InboxState = Record<InboxList, InboxSection>;

const EMPTY_SECTION: InboxSection = { items: [], cursor: null, loaded: false };

export function emptyInbox(): InboxState {
  return { needs_you: EMPTY_SECTION, recent: EMPTY_SECTION };
}

const time = (iso: string) => {
  const at = Date.parse(iso);
  return Number.isNaN(at) ? 0 : at;
};

/** Negative when `a` comes first in `list`. */
export function compareIn(list: InboxList, a: NotificationItem, b: NotificationItem): number {
  const delta = time(a.created_at) - time(b.created_at);
  return list === 'needs_you' ? delta : -delta;
}

/** Each id once (the last copy wins, at the first copy's place), in the list's order. */
function ordered(list: InboxList, items: NotificationItem[]): NotificationItem[] {
  const byId = new Map<string, NotificationItem>();
  for (const item of items) byId.set(item.id, item);
  // Array.sort is stable: items with the same time keep the server's order.
  return [...byId.values()].sort((a, b) => compareIn(list, a, b));
}

const other = (list: InboxList): InboxList => (list === 'needs_you' ? 'recent' : 'needs_you');

function without(section: InboxSection, ids: Set<string>): InboxSection {
  return section.items.some((item) => ids.has(item.id))
    ? { ...section, items: section.items.filter((item) => !ids.has(item.id)) }
    : section;
}

/**
 * A page of `list` arrived. `more`: it is the next page ("Load more"), appended.
 * Otherwise it is the first page, read again: it replaces the items it covers and
 * keeps those loaded past it, so a live update does not drop what "Load more" showed.
 */
export function applyPage(
  state: InboxState,
  list: InboxList,
  page: InboxPage,
  { more = false }: { more?: boolean } = {},
): InboxState {
  const current = state[list];
  const ids = new Set(page.items.map((item) => item.id));
  let section: InboxSection;
  if (more) {
    section = { items: ordered(list, [...current.items, ...page.items]), cursor: page.cursor, loaded: true };
  } else if (!current.loaded || page.cursor === null || current.items.length <= page.items.length || !page.items.length) {
    section = { items: ordered(list, page.items), cursor: page.cursor, loaded: true };
  } else {
    const last = page.items[page.items.length - 1];
    const tail = current.items.filter((item) => !ids.has(item.id) && compareIn(list, item, last) > 0);
    section = { items: ordered(list, [...page.items, ...tail]), cursor: current.cursor, loaded: true };
  }
  return { ...state, [list]: section, [other(list)]: without(state[other(list)], ids) } as InboxState;
}

/** Items read here: `all`, or these ids. */
export function applyRead(state: InboxState, target: { ids: string[] } | { all: true }, now = new Date().toISOString()): InboxState {
  const ids = 'all' in target ? null : new Set(target.ids);
  const read = (section: InboxSection): InboxSection => {
    if (!section.items.some((item) => item.unread && (!ids || ids.has(item.id)))) return section;
    return {
      ...section,
      items: section.items.map((item) =>
        item.unread && (!ids || ids.has(item.id)) ? { ...item, unread: false, read_at: item.read_at ?? now } : item,
      ),
    };
  };
  return { needs_you: read(state.needs_you), recent: read(state.recent) };
}

/** A wait was closed (`item` is the server's answer): it leaves "Needs you" for "Recent". */
export function applyClosed(state: InboxState, item: NotificationItem): InboxState {
  const ids = new Set([item.id]);
  const recent = state.recent;
  return {
    needs_you: without(state.needs_you, ids),
    recent: { ...recent, items: ordered('recent', [item, ...recent.items.filter((i) => i.id !== item.id)]) },
  };
}

/** Waits closed on the server (live events): they leave "Needs you", also from the
 *  pages "Load more" brought, which a new first page does not cover. */
export function applyClosedIds(state: InboxState, ids: Iterable<string>): InboxState {
  const closed = new Set(ids);
  if (!closed.size) return state;
  const needsYou = without(state.needs_you, closed);
  return needsYou === state.needs_you ? state : { ...state, needs_you: needsYou };
}

/** Whether the inbox has unread items loaded (for "Mark all read"). */
export function hasUnread(state: InboxState): boolean {
  return state.needs_you.items.some((i) => i.unread) || state.recent.items.some((i) => i.unread);
}

/** A count on a small badge: "1" … "99", then "99+". */
export function countText(count: number): string {
  return count > 99 ? '99+' : String(count);
}

export type BellView = {
  /** The open waits, when there are any. */
  count: string | null;
  /** Unread items and no open waits: a dot. */
  dot: boolean;
  /** The button's accessible name. */
  label: string;
};

export function bellView(counts: NotificationCounts | null): BellView {
  const waits = counts?.open_waits ?? 0;
  const unread = counts?.unread ?? 0;
  if (waits > 0) {
    const label = unread > 0 ? msg('shell.notifications.bell.waitingAndUnread', { waits, unread }) : msg('shell.notifications.bell.waiting', { waits });
    return { count: countText(waits), dot: false, label: translate(label) };
  }
  if (unread > 0) return { count: null, dot: true, label: translate(msg('shell.notifications.bell.unread', { unread })) };
  return { count: null, dot: false, label: translate(msg('shell.notifications.title')) };
}

/** "just now", "5 min ago", "3 h ago", "yesterday", "4 days ago", then the date. */
export function timeAgo(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return '';
  const at = Date.parse(iso);
  if (Number.isNaN(at)) return '';
  const minutes = Math.floor((now - at) / 60_000);
  if (minutes < 1) return translate(msg('shell.time.now'));
  if (minutes < 60) return translate(msg('shell.time.minutesAgo', { minutes }));
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return translate(msg('shell.time.hoursAgo', { hours }));
  const days = Math.floor(hours / 24);
  if (days < 2) return translate(msg('shell.time.yesterday'));
  if (days < 7) return translate(msg('shell.time.daysAgo', { days }));
  const date = new Date(at);
  const sameYear = date.getFullYear() === new Date(now).getFullYear();
  return formatter().dateTime(date, { month: 'short', day: 'numeric', ...(sameYear ? {} : { year: 'numeric' }) });
}

/** The path an item opens in Nexus, or null: only a path of this site, never another one. */
export function itemPath(link: string | null | undefined): string | null {
  if (!link || !link.startsWith('/')) return null;
  // "//host" and "/\host" are other sites to a browser.
  if (link.startsWith('//') || link.startsWith('/\\')) return null;
  return link;
}
