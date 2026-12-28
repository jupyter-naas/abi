// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test', getOllamaUrl: () => 'http://ollama.invalid' }));
vi.mock('next/navigation', () => ({ useRouter: () => ({}), usePathname: () => '/settings/announcements' }));
// The kit's menu has its own tests: its rows as plain buttons.
vi.mock('@/components/ui/menu', () => ({
  Menu: ({ testId, items }: { testId: string; items: { id: string; onSelect: () => void }[] }) =>
    createElement(
      'span',
      { 'data-testid': testId },
      items.map((item) => createElement('button', { key: item.id, 'data-item': item.id, onClick: item.onSelect })),
    ),
}));

import { mount, type Mounted } from '@/lib/testing/mount';
import { useAuthStore, type User } from '@/stores/auth';
import type { Announcement, AnnouncementPlace, AnnouncementState } from '@/lib/announcements';
import { dateProblem, defaultEnd, fromField, toField } from './announcement-dates';
import { AnnouncementsSettings } from './announcements-settings';

const root: User = { id: 'root', email: 'root@example.invalid', name: 'Root', createdAt: new Date() };
const row = (id: string, state: AnnouncementState): Announcement => ({
  id,
  type: 'warning',
  title: `Title ${id}`,
  message: '',
  starts_at: null,
  ends_at: '2099-01-01T10:00:00Z',
  state,
  published_at: state === 'draft' ? null : '2026-12-01T10:00:00Z',
  author: 'Root',
  created_at: '2026-12-01T09:00:00Z',
});

let rows: Announcement[];
let writes: { method: string; path: string; body: Record<string, unknown> | null }[];
let refuse: string | null;
let mounted: Mounted | null = null;

const show = async (place: AnnouncementPlace = { level: 'platform' }) => {
  mounted = await mount(AnnouncementsSettings, { place });
  await mounted.waitFor(() => expect(mounted!.host.querySelector('[data-action="create"], [role="alert"]')).not.toBeNull());
  return mounted;
};
const dialog = (selector: string) => document.querySelector(`[data-dialog="announcement"] ${selector}`);
const items = (id: string) =>
  [...mounted!.host.querySelectorAll(`[data-testid="announcement-actions-${id}"] button`)].map((b) => b.getAttribute('data-item'));
const item = (id: string, action: string) =>
  mounted!.host.querySelector(`[data-testid="announcement-actions-${id}"] [data-item="${action}"]`);

beforeEach(() => {
  rows = [];
  writes = [];
  refuse = null;
  useAuthStore.setState({ user: root, view: null, viewer: null, csrfToken: 'csrf', isAuthenticated: true });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const path = new URL(input).pathname;
      const method = init.method ?? 'GET';
      if (method === 'GET') return Response.json({ announcements: rows });
      writes.push({ method, path, body: init.body ? JSON.parse(String(init.body)) : null });
      if (refuse && path.endsWith(refuse)) return Response.json({ detail: 'Refused' }, { status: 422 });
      if (method === 'DELETE') return new Response(null, { status: 204 });
      return Response.json(row('new', 'draft'));
    }),
  );
});

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  vi.unstubAllGlobals();
});

describe('Settings › Announcements', () => {
  it('writes one: the banner as it will be, then a draft, then published', async () => {
    await show({ level: 'organization', id: 'org-1' });
    expect(mounted!.host.textContent).toContain('No announcements yet');
    await mounted!.click(mounted!.host.querySelector('[data-action="create"]'));
    expect((dialog('[data-action="publish"]') as HTMLButtonElement).disabled).toBe(true);
    await mounted!.type(dialog('#announcement-title'), 'Maintenance tonight');
    await mounted!.type(dialog('#announcement-message'), '**22:00**');
    const tabs = [...document.querySelectorAll('[data-dialog="announcement"] [role="tab"]')];
    expect(tabs.map((tab) => tab.textContent)).toEqual(['Information', 'Warning', 'Critical']);
    await mounted!.click(tabs[2]);
    const preview = dialog('[data-announcement-preview]')!;
    expect(preview.querySelector('[data-announcement-type="critical"]')?.textContent).toContain('Maintenance tonight');
    expect(preview.querySelector('strong')?.textContent).toBe('22:00');
    await mounted!.click(dialog('[data-action="publish"]'));
    await mounted!.waitFor(() => expect(writes).toHaveLength(2));
    expect(writes[0]).toMatchObject({
      method: 'POST',
      path: '/api/organizations/org-1/announcements',
      body: { type: 'critical', title: 'Maintenance tonight', message: '**22:00**', starts_at: null },
    });
    expect(String(writes[0].body?.ends_at)).toMatch(/Z$/);
    expect(writes[1].path).toBe('/api/organizations/org-1/announcements/new/publish');
    await mounted!.waitFor(() => expect(dialog('*')).toBeNull());
  });

  it('writes one draft only when its publication has to be tried again', async () => {
    refuse = '/publish';
    await show({ level: 'workspace', id: 'ws-1' });
    await mounted!.click(mounted!.host.querySelector('[data-action="create"]'));
    await mounted!.type(dialog('#announcement-title'), 'Hello');
    await mounted!.click(dialog('[data-action="publish"]'));
    await mounted!.waitFor(() => expect(dialog('[role="alert"]')?.textContent).toContain('Refused'));
    refuse = null;
    await mounted!.click(dialog('[data-action="publish"]'));
    await mounted!.waitFor(() => expect(writes).toHaveLength(4));
    expect(writes.map((write) => `${write.method} ${write.path.replace('/api/workspaces/ws-1/announcements', '')}`)).toEqual([
      'POST ',
      'POST /new/publish',
      'PUT /new',
      'POST /new/publish',
    ]);
  });

  it('offers on each what its state allows: only a draft is deleted', async () => {
    rows = (['draft', 'scheduled', 'live', 'ended', 'withdrawn'] as const).map((state) => row(state, state));
    await show();
    expect(items('draft')).toEqual(['edit', 'publish', 'delete']);
    expect(items('scheduled')).toEqual(['edit', 'withdraw']);
    expect(items('live')).toEqual(['edit', 'withdraw']);
    expect(items('ended')).toEqual(['edit']);
    expect(items('withdrawn')).toEqual(['edit', 'publish']);
    await mounted!.click(item('live', 'withdraw'));
    await mounted!.waitFor(() => expect(writes[0]?.path).toBe('/api/platform/announcements/live/withdraw'));
  });

  it('only saves one that is published', async () => {
    rows = [row('live', 'live')];
    await show();
    await mounted!.click(mounted!.host.querySelector('[data-announcement="live"]'));
    expect(dialog('[data-action="publish"]')).toBeNull();
    await mounted!.click(dialog('[data-action="save"]'));
    await mounted!.waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0]).toMatchObject({
      method: 'PUT',
      // It keeps the start the list shows: its publication's.
      body: { starts_at: '2026-12-01T10:00:00.000Z', ends_at: '2099-01-01T10:00:00.000Z' },
    });
  });
});

describe('the dates of an announcement', () => {
  const form = (starts: string, ends: string) => ({ type: 'info' as const, title: 'T', message: '', starts, ends });
  const now = Date.parse('2026-12-28T12:00:00Z');

  it('go to the field and back, in the browser time zone', () => {
    expect(fromField(toField('2026-12-28T12:30:00Z'))).toBe('2026-12-28T12:30:00.000Z');
    expect(toField(null)).toBe('');
    expect(fromField('')).toBeNull();
    expect(fromField('soon')).toBeNull();
  });

  it('end in a week by default, and always after their start', () => {
    expect(Date.parse(fromField(defaultEnd(new Date(now)))!) - now).toBeGreaterThan(6 * 86_400_000);
    expect(dateProblem(form('', ''), false, now)).toBe('endMissing');
    expect(dateProblem(form('2026-12-30T10:00', '2026-12-30T10:00'), false, now)).toBe('endBeforeStart');
    expect(dateProblem(form('', '2026-12-01T10:00'), true, now)).toBe('endPast');
    expect(dateProblem(form('', '2026-12-01T10:00'), false, now)).toBeNull();
    expect(dateProblem(form('', '2027-01-01T10:00'), true, now)).toBeNull();
  });
});
