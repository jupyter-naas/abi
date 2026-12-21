// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { mount, type Mounted } from '@/lib/testing/mount';
import UsagePage from './usage';

const requests = vi.hoisted(() => vi.fn());

vi.mock('@/lib/config', () => ({ getApiUrl: () => 'https://api.example.test' }));
vi.mock('@/stores/auth', () => ({
  // The signed-in cookie remains authoritative before the user store is filled.
  useAuthStore: Object.assign((select: (state: { user: null }) => unknown) => select({ user: null }), {
    persist: { hasHydrated: () => true, onFinishHydration: () => () => undefined },
  }),
  authFetch: requests,
}));

let mounted: Mounted | null = null;

afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
  requests.mockReset();
});

describe('Account Usage', () => {
  it('reads with the cookie session and refreshes the selected period without the settings cache', async () => {
    requests.mockImplementation(async (url: string) => {
      const { searchParams } = new URL(url);
      return Response.json({
        timezone: searchParams.get('timezone'),
        period_start: searchParams.get('period') === 'this_year' ? '2026-01-01' : '2026-12-21',
        total_events: searchParams.get('period') === 'this_year' ? 42 : 0,
        page_views: 0,
        top_page: null,
        days: [{ date: '2026-12-20', events: 42 }, { date: '2026-12-21', events: 0 }],
        events: [
          { event_id: 'login', event_name: 'login', page_path: '/auth/login', workspace_name: null, timestamp: '2026-12-20T13:00:00Z' },
          { event_id: 'upload', event_name: 'file_uploaded', page_path: '/workspace/ws-1/files', workspace_name: 'Example', timestamp: '2026-12-20T14:00:00Z' },
        ],
      });
    });
    mounted = await mount(UsagePage, {});
    await mounted.flush();
    expect(mounted.host.textContent).toContain('File Uploaded');
    expect(mounted.host.textContent).toContain('Login');
    expect(mounted.host.querySelectorAll('[data-in-period="true"]')).toHaveLength(1);
    expect(mounted.host.querySelectorAll('[data-in-period="false"]')).toHaveLength(1);
    expect(requests).toHaveBeenCalledWith(
      expect.stringContaining('/api/auth/usage?period=this_week&timezone='),
      expect.objectContaining({ cache: 'no-store' }),
      { settingsCache: false },
    );
    const year = [...mounted.host.querySelectorAll<HTMLButtonElement>('[role="radio"]')]
      .find((button) => button.textContent === 'This year')!;
    await mounted.click(year);
    await mounted.flush();
    expect(mounted.host.textContent).toContain('42');
    expect(mounted.host.querySelectorAll('[data-in-period="true"]')).toHaveLength(2);
    expect(requests).toHaveBeenLastCalledWith(
      expect.stringContaining('/api/auth/usage?period=this_year&timezone='),
      expect.objectContaining({ cache: 'no-store' }),
      { settingsCache: false },
    );
  });
});
