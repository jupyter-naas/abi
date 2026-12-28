// @vitest-environment jsdom
import { act } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
const page = vi.hoisted(() => ({ path: '/workspace/ws-1/home' }));
vi.mock('next/navigation', () => ({ usePathname: () => page.path }));

import { mount, type Mounted } from '@/lib/testing/mount';
import { useAuthStore, type User } from '@/stores/auth';
import { announcementsChanged, announcementScope, type CurrentAnnouncement } from '@/lib/announcements';
import { AnnouncementBanner, READ_EVERY_MS } from './announcement-banner';

const alice: User = { id: 'alice', email: 'alice@example.invalid', name: 'Alice', createdAt: new Date() };
const one = (id: string, change: Partial<CurrentAnnouncement> = {}): CurrentAnnouncement => ({
  id,
  revision: 1,
  type: 'info',
  title: `Title ${id}`,
  message: '',
  ends_at: '2030-01-01T00:00:00Z',
  ...change,
});

let current: CurrentAnnouncement[];
let calls: { method: string; url: string; body: unknown }[];
let status: number;
let mounted: Mounted | null = null;

const reads = () => calls.filter((call) => call.method === 'GET');
const show = async () => {
  mounted = await mount(AnnouncementBanner, {});
  await mounted.waitFor(() => expect(reads().length).toBeGreaterThan(0));
  await mounted.flush();
  return mounted.host;
};
const bar = () => mounted!.host.querySelector('[data-announcement-type]');
const button = (action: string) => mounted!.host.querySelector(`[data-action="${action}"]`);

beforeEach(() => {
  page.path = '/workspace/ws-1/home';
  current = [];
  calls = [];
  status = 200;
  useAuthStore.setState({ user: alice, view: null, viewer: null, csrfToken: 'csrf', isAuthenticated: true });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const method = init.method ?? 'GET';
      const url = new URL(input);
      calls.push({ method, url: url.pathname + url.search, body: init.body ? JSON.parse(String(init.body)) : null });
      if (method === 'POST') return new Response(null, { status: 204 });
      return status === 200 ? Response.json({ announcements: current }) : new Response(null, { status });
    }),
  );
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('the banner of the announcements', () => {
  it('asks for what is on for the page', () => {
    expect(announcementScope('/workspace/ws-1/chat/c1')).toBe('workspace_id=ws-1');
    expect(announcementScope('/org/acme/workspace/ws-1/home')).toBe('workspace_id=ws-1');
    expect(announcementScope('/organizations/org-1/settings/users')).toBe('organization_id=org-1');
    expect(announcementScope('/settings/general')).toBe('');
    expect(announcementScope(null)).toBe('');
  });

  it('shows nothing, and takes no room, while nothing is on', async () => {
    const host = await show();
    expect(host.innerHTML).toBe('');
    expect(document.documentElement.hasAttribute('data-announcement')).toBe(false);
    expect(reads()[0].url).toBe('/api/announcements/current?workspace_id=ws-1');
  });

  it('asks nothing for someone who is not signed in', async () => {
    useAuthStore.setState({ user: null, isAuthenticated: false });
    mounted = await mount(AnnouncementBanner, {});
    await mounted.flush();
    expect(calls).toEqual([]);
  });

  it('says the type in words, and reads a critical one out at once', async () => {
    current = [one('a', { type: 'critical' })];
    await show();
    expect(bar()?.getAttribute('data-announcement-type')).toBe('critical');
    expect(mounted!.host.querySelector('[role="alert"]')?.textContent).toBe('Critical Title a');
    expect(document.documentElement.hasAttribute('data-announcement')).toBe(true);
    // Neither closed nor with details it does not have.
    expect(button('close')).toBeNull();
    expect(button('details')).toBeNull();
    expect(button('next')).toBeNull();
  });

  it('shows one at a time, the first first, the others one click away', async () => {
    current = [one('a', { type: 'warning' }), one('b'), one('c')];
    await show();
    expect(mounted!.host.querySelectorAll('[data-announcement-type]')).toHaveLength(1);
    expect(mounted!.host.querySelector('[role="status"]')?.textContent).toBe('Warning Title a');
    expect(button('next')?.textContent).toContain('1 of 3');
    await mounted!.click(button('next'));
    expect(bar()?.textContent).toContain('Title b');
    await mounted!.click(button('next'));
    await mounted!.click(button('next'));
    expect(bar()?.textContent).toContain('Title a');
  });

  it('closes one for good, with the words the person had on screen, then shows the next', async () => {
    current = [one('a', { revision: 3 }), one('b')];
    await show();
    await mounted!.click(button('close'));
    await mounted!.waitFor(() => expect(calls.some((call) => call.method === 'POST')).toBe(true));
    expect(calls.find((call) => call.method === 'POST')).toMatchObject({ url: '/api/announcements/a/close', body: { revision: 3 } });
    expect(bar()?.textContent).toContain('Title b');
  });

  it('opens the message in a dialog: bold, italics and links, nothing else', async () => {
    current = [one('a', { message: '**Tonight** see [status](https://example.com)\n\n# Big\n\n<img src=x> [no](javascript:alert(1))' })];
    await show();
    await mounted!.click(button('details'));
    await mounted!.waitFor(() => expect(document.querySelector('.announcement-message')).not.toBeNull());
    const message = document.querySelector('.announcement-message')!;
    expect(message.querySelector('strong')?.textContent).toBe('Tonight');
    expect(message.querySelector('a')?.getAttribute('href')).toBe('https://example.com');
    expect(message.querySelector('a')?.getAttribute('rel')).toContain('noopener');
    expect(message.querySelector('h1, img, [href^="javascript"]')).toBeNull();
    expect(message.textContent).toContain('Big');
  });

  it('in a view, is the one of the workspace viewed and closes nothing', async () => {
    page.path = '/account';
    const view = { person: { id: 'bob', name: 'Bob' }, workspace: { id: 'ws-9', name: 'Nine' }, ends_at: '2030-01-01T00:00:00Z' };
    useAuthStore.setState({ view: view as never });
    current = [one('a', { message: 'More' })];
    await show();
    expect(reads()[0].url).toBe('/api/announcements/current?workspace_id=ws-9');
    expect(button('details')).not.toBeNull();
    expect(button('close')).toBeNull();
  });

  it('reads again within a minute, unless the tab is hidden', async () => {
    expect(READ_EVERY_MS).toBeLessThan(60_000);
    const every = vi.spyOn(window, 'setInterval');
    await show();
    const tick = every.mock.calls.find((call) => call[1] === READ_EVERY_MS)![0] as () => void;
    current = [one('a')];
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    const before = reads().length;
    await act(async () => tick());
    await mounted!.flush();
    expect(reads()).toHaveLength(before);
    visibility.mockReturnValue('visible');
    await act(async () => tick());
    await mounted!.waitFor(() => expect(bar()).not.toBeNull());
    visibility.mockRestore();
    every.mockRestore();
  });

  it('follows a change made here: one appears, then leaves', async () => {
    await show();
    current = [one('a')];
    await act(async () => announcementsChanged());
    await mounted!.waitFor(() => expect(bar()).not.toBeNull());
    current = [];
    await act(async () => announcementsChanged());
    await mounted!.waitFor(() => expect(bar()).toBeNull());
    expect(document.documentElement.hasAttribute('data-announcement')).toBe(false);
  });

  it('keeps what it shows when a read fails', async () => {
    current = [one('a')];
    await show();
    status = 503;
    const before = reads().length;
    await act(async () => announcementsChanged());
    await mounted!.waitFor(() => expect(reads().length).toBeGreaterThan(before));
    await mounted!.flush();
    expect(bar()?.textContent).toContain('Title a');
  });
});
