// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';

import type { NotificationItem } from './api';
import {
  applyClosed,
  applyClosedIds,
  applyPage,
  applyRead,
  bellView,
  countText,
  emptyInbox,
  hasUnread,
  itemPath,
  timeAgo,
} from './inbox-model';
import { registerTestCatalog } from '@/i18n/testing';

registerTestCatalog();

function item(id: string, minute: number, extra: Partial<NotificationItem> = {}): NotificationItem {
  const at = new Date(Date.UTC(2026, 11, 1, 10, minute)).toISOString();
  return {
    id,
    category: 'needs_you',
    title: `Item ${id}`,
    body: '',
    link: '',
    workspace_id: null,
    workspace_name: null,
    closable: false,
    open: true,
    unread: true,
    created_at: at,
    updated_at: at,
    read_at: null,
    closed_at: null,
    ...extra,
  };
}

const ids = (items: NotificationItem[]) => items.map((i) => i.id);

describe('the inbox model', () => {
  it('orders open waits oldest first and the rest newest first', () => {
    let inbox = applyPage(emptyInbox(), 'needs_you', { items: [item('b', 5), item('a', 1)], cursor: null });
    inbox = applyPage(inbox, 'recent', { items: [item('c', 2), item('d', 9)], cursor: null });
    expect(ids(inbox.needs_you.items)).toEqual(['a', 'b']);
    expect(ids(inbox.recent.items)).toEqual(['d', 'c']);
    expect(inbox.needs_you.loaded && inbox.recent.loaded).toBe(true);
  });

  it('appends the next page and keeps each id once', () => {
    let inbox = applyPage(emptyInbox(), 'recent', { items: [item('c', 9), item('b', 8)], cursor: 'p2' });
    inbox = applyPage(inbox, 'recent', { items: [item('b', 8, { title: 'again' }), item('a', 7)], cursor: null }, { more: true });
    expect(ids(inbox.recent.items)).toEqual(['c', 'b', 'a']);
    expect(inbox.recent.items[1].title).toBe('again');
    expect(inbox.recent.cursor).toBeNull();
  });

  it('reads the first page again without dropping what Load more showed', () => {
    let inbox = applyPage(emptyInbox(), 'recent', { items: [item('d', 9), item('c', 8)], cursor: 'p2' });
    inbox = applyPage(inbox, 'recent', { items: [item('b', 7), item('a', 6)], cursor: 'p3' }, { more: true });
    // A new item arrived, `d` went away; the first page is now e, c.
    inbox = applyPage(inbox, 'recent', { items: [item('e', 10), item('c', 8)], cursor: 'p2b' });
    expect(ids(inbox.recent.items)).toEqual(['e', 'c', 'b', 'a']);
    expect(inbox.recent.cursor).toBe('p3');
  });

  it('removes a wait closed elsewhere, also one that Load more brought', () => {
    let inbox = applyPage(emptyInbox(), 'needs_you', { items: [item('a', 1), item('b', 2)], cursor: 'p2' });
    inbox = applyPage(inbox, 'needs_you', { items: [item('c', 3), item('d', 4)], cursor: null }, { more: true });
    // `d` is closed on the server: the first page read again does not cover it.
    inbox = applyPage(inbox, 'needs_you', { items: [item('a', 1), item('b', 2)], cursor: 'p2' });
    expect(ids(inbox.needs_you.items)).toEqual(['a', 'b', 'c', 'd']);
    inbox = applyClosedIds(inbox, ['d']);
    expect(ids(inbox.needs_you.items)).toEqual(['a', 'b', 'c']);
    expect(applyClosedIds(inbox, [])).toBe(inbox);
    expect(applyClosedIds(inbox, ['unknown'])).toBe(inbox);
  });

  it('replaces the list when the first page holds everything', () => {
    let inbox = applyPage(emptyInbox(), 'recent', { items: [item('b', 7)], cursor: 'p2' });
    inbox = applyPage(inbox, 'recent', { items: [item('a', 6)], cursor: null }, { more: true });
    inbox = applyPage(inbox, 'recent', { items: [item('c', 9)], cursor: null });
    expect(ids(inbox.recent.items)).toEqual(['c']);
  });

  it('keeps an item in one list only: the one whose page brought it last', () => {
    let inbox = applyPage(emptyInbox(), 'needs_you', { items: [item('a', 1)], cursor: null });
    inbox = applyPage(inbox, 'recent', { items: [item('a', 1, { open: false })], cursor: null });
    expect(ids(inbox.needs_you.items)).toEqual([]);
    expect(ids(inbox.recent.items)).toEqual(['a']);
  });

  it('applies a read locally, one item or all', () => {
    let inbox = applyPage(emptyInbox(), 'needs_you', { items: [item('a', 1)], cursor: null });
    inbox = applyPage(inbox, 'recent', { items: [item('b', 2), item('c', 3, { unread: false })], cursor: null });
    const one = applyRead(inbox, { ids: ['b'] }, '2026-12-01T12:00:00.000Z');
    expect(one.recent.items.find((i) => i.id === 'b')).toMatchObject({ unread: false, read_at: '2026-12-01T12:00:00.000Z' });
    expect(one.needs_you.items[0].unread).toBe(true);
    expect(hasUnread(one)).toBe(true);
    const all = applyRead(one, { all: true });
    expect(hasUnread(all)).toBe(false);
    // Nothing to change: the same object.
    expect(applyRead(all, { all: true })).toEqual(all);
  });

  it('moves a closed wait from Needs you to Recent', () => {
    let inbox = applyPage(emptyInbox(), 'needs_you', { items: [item('a', 1, { closable: true }), item('b', 2)], cursor: null });
    inbox = applyPage(inbox, 'recent', { items: [item('c', 3), item('z', 0)], cursor: null });
    const closed = item('a', 1, { closable: true, open: false, closed_at: '2026-12-01T11:00:00Z' });
    const next = applyClosed(inbox, closed);
    expect(ids(next.needs_you.items)).toEqual(['b']);
    expect(ids(next.recent.items)).toEqual(['c', 'a', 'z']);
    expect(next.recent.items[1].open).toBe(false);
  });
});

describe('the bell', () => {
  it('shows the open waits as a count, unread items as a dot', () => {
    expect(bellView({ open_waits: 3, unread: 5 })).toEqual({
      count: '3',
      dot: false,
      label: 'Notifications, 3 waiting for you, 5 unread',
    });
    expect(bellView({ open_waits: 0, unread: 2 })).toEqual({ count: null, dot: true, label: 'Notifications, 2 unread' });
    expect(bellView({ open_waits: 0, unread: 0 })).toEqual({ count: null, dot: false, label: 'Notifications' });
    expect(bellView(null).label).toBe('Notifications');
  });

  it('caps the count', () => {
    expect(countText(99)).toBe('99');
    expect(countText(150)).toBe('99+');
    expect(bellView({ open_waits: 120, unread: 0 }).count).toBe('99+');
  });
});

describe('timeAgo', () => {
  const now = Date.parse('2026-12-01T12:00:00Z');
  it('says how long ago, in words', () => {
    expect(timeAgo('2026-12-01T11:59:40Z', now)).toBe('just now');
    expect(timeAgo('2026-12-01T11:55:00Z', now)).toBe('5 min ago');
    expect(timeAgo('2026-12-01T09:00:00Z', now)).toBe('3 h ago');
    expect(timeAgo('2026-11-30T10:00:00Z', now)).toBe('yesterday');
    expect(timeAgo('2026-11-27T12:00:00Z', now)).toBe('4 days ago');
    expect(timeAgo('2026-11-01T12:00:00Z', now)).toBe('Nov 1');
    expect(timeAgo('2025-11-01T12:00:00Z', now)).toBe('Nov 1, 2025');
    expect(timeAgo(null, now)).toBe('');
    expect(timeAgo('soon', now)).toBe('');
  });
});

describe('itemPath', () => {
  it('opens only a path of this site', () => {
    expect(itemPath('/workspace/w/chat/1')).toBe('/workspace/w/chat/1');
    expect(itemPath('')).toBeNull();
    expect(itemPath('https://example.com/x')).toBeNull();
    expect(itemPath('//example.com/x')).toBeNull();
    expect(itemPath('/\\example.com')).toBeNull();
    expect(itemPath('javascript:alert(1)')).toBeNull();
  });
});
