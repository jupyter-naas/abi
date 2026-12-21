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

const SIGN_IN = 'http://ontology.naas.ai/nexus/OpenSession';
const UPLOAD = 'http://ontology.naas.ai/abi/object_storage/ObjectPut';

function event(id: string, label: string, extra: Record<string, unknown> = {}) {
  return {
    id,
    event_type: UPLOAD,
    kind: '',
    label,
    service: 'object_storage',
    category: 'activity',
    outcome: 'success',
    timestamp: '2026-12-20T14:00:00Z',
    user_id: null,
    user_email: null,
    workspace_id: 'ws-1',
    workspace_name: 'Example',
    page_path: null,
    ...extra,
  };
}

function answer(url: string) {
  const { searchParams } = new URL(url);
  const year = searchParams.get('period') === 'this_year';
  const offset = Number(searchParams.get('offset') ?? 0);
  const total = year ? 42 : 3;
  return Response.json({
    timezone: searchParams.get('timezone'),
    period_start: year ? '2026-01-01' : '2026-12-21',
    total_events: total,
    page_views: 0,
    top_page: null,
    days: [{ date: '2026-12-20', events: 42 }, { date: '2026-12-21', events: 0 }],
    filters: { categories: ['interaction', 'activity'], types: [], outcomes: [] },
    facets: {
      categories: [{ name: 'activity', count: 2 }, { name: 'access', count: 5 }],
      outcomes: [{ name: 'success', count: 2 }, { name: 'denied', count: 5 }],
      types: [
        { key: SIGN_IN, event_type: SIGN_IN, kind: '', label: 'Session opened', service: 'nexus', category: 'activity', count: 1 },
        { key: UPLOAD, event_type: UPLOAD, kind: '', label: 'Object put', service: 'object_storage', category: 'activity', count: 1 },
      ],
    },
    feed: {
      total,
      offset,
      limit: 50,
      events: offset
        ? [event('more', 'Later page')]
        : [
            event('session', 'Session opened', { event_type: SIGN_IN, service: 'nexus', workspace_id: null, workspace_name: null }),
            event('upload', 'Object put'),
          ],
    },
    history_since: '2026-12-21T09:00:00.000Z',
  });
}

const radio = (host: HTMLElement, name: string) =>
  [...host.querySelectorAll<HTMLButtonElement>('[role="radio"]')].find((b) => b.textContent === name)!;

describe('Account Usage', () => {
  it('reads with the cookie session and refreshes the selected period without the settings cache', async () => {
    requests.mockImplementation(async (url: string) => answer(url));
    mounted = await mount(UsagePage, {});
    await mounted.flush();
    expect(mounted.host.textContent).toContain('Session opened');
    expect(mounted.host.textContent).toContain('Object put');
    expect(mounted.host.textContent).toContain('Files · Example');
    expect(mounted.host.textContent).toContain('Activity recorded since');
    expect(mounted.host.querySelectorAll('[data-in-period="true"]')).toHaveLength(1);
    expect(mounted.host.querySelectorAll('[data-in-period="false"]')).toHaveLength(1);
    expect(requests).toHaveBeenCalledWith(
      expect.stringContaining('/api/auth/usage?period=this_week&timezone='),
      expect.objectContaining({ cache: 'no-store' }),
      { settingsCache: false },
    );
    expect(requests.mock.calls[0][0]).toContain('categories=activity%2Cinteraction');
    await mounted.click(radio(mounted.host, 'This year'));
    await mounted.flush();
    expect(mounted.host.textContent).toContain('42');
    expect(mounted.host.querySelectorAll('[data-in-period="true"]')).toHaveLength(2);
    expect(requests).toHaveBeenLastCalledWith(
      expect.stringContaining('/api/auth/usage?period=this_year&timezone='),
      expect.objectContaining({ cache: 'no-store' }),
      { settingsCache: false },
    );
  });

  it('filters by category and pages the feed', async () => {
    requests.mockImplementation(async (url: string) => answer(url));
    mounted = await mount(UsagePage, {});
    await mounted.flush();
    const access = [...mounted.host.querySelectorAll<HTMLButtonElement>('[aria-pressed]')].find((b) =>
      b.textContent?.startsWith('Access checks'),
    )!;
    expect(access.getAttribute('aria-pressed')).toBe('false');
    await mounted.click(access);
    await mounted.flush();
    expect(requests.mock.lastCall?.[0]).toContain('categories=activity%2Cinteraction%2Caccess');
    // Denied records exist in the period: the outcome filter is offered.
    await mounted.click(radio(mounted.host, 'Denied'));
    await mounted.flush();
    expect(requests.mock.lastCall?.[0]).toContain('outcomes=denied');

    const more = [...mounted.host.querySelectorAll<HTMLButtonElement>('button')].find((b) => b.textContent === 'Show more')!;
    expect(mounted.host.textContent).toContain('2 of 3');
    await mounted.click(more);
    await mounted.flush();
    expect(requests.mock.lastCall?.[0]).toContain('offset=2');
    expect(mounted.host.textContent).toContain('Later page');
    expect(mounted.host.textContent).not.toContain('Show more');
  });
});
