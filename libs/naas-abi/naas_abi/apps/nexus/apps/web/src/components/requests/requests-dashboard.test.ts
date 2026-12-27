// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Result } from '@/app/settings/system/data/data-api';
import type { TracesApi } from '@/app/settings/system/traces/traces-api';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { StreamFrame } from '@/components/activity/activity-live-ui';
import type { RequestsApi } from './requests-api';
import { RequestsDashboard } from './requests-dashboard';
import type { LiveRequestsQuery, LiveRequestsStream } from './requests-live';
import type { RequestRow, RequestsPage, RequestsSummary } from './requests-types';

let search = '';
const replace = vi.fn();
const push = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace, push }),
  usePathname: () => '/settings/activity/requests',
  useSearchParams: () => new URLSearchParams(search),
}));

const row = (actor: string, seq: number, fields: Partial<RequestRow> = {}): RequestRow => ({
  id: `${actor}/${seq}`,
  actor,
  actor_kind: actor.startsWith('usr_') ? 'user' : 'service',
  actor_name: actor === 'usr_a' ? 'Ada' : null,
  seq,
  at: '2026-12-08T11:30:00+00:00',
  method: 'GET',
  path: `/api/things/${seq}`,
  status: 200,
  duration_ms: 12,
  correlation_id: `req-${seq}`,
  trace_id: null,
  attributes: { method: 'GET', path: `/api/things/${seq}`, ip: '10.0.0.1' },
  ...fields,
});

const SUMMARY: RequestsSummary = {
  since: '2026-12-07T12:00:00+00:00',
  until: '2026-12-08T12:00:00+00:00',
  bucket_seconds: 1800,
  total: 3,
  errors: 1,
  client_errors: 0,
  error_rate: 1 / 3,
  p95_ms: 1400,
  actors: 2,
  truncated: false,
  classes: [
    { status_class: '2xx', count: 2 },
    { status_class: '5xx', count: 1 },
  ],
  timeline: [{ at: '2026-12-08T11:30:00+00:00', counts: { '2xx': 2, '5xx': 1 } }],
  top_actors: [
    { actor: 'usr_a', kind: 'user', name: 'Ada', count: 2, errors: 0, last_at: '2026-12-08T11:30:00+00:00', p95_ms: 20 },
    { actor: 'svc', kind: 'service', count: 1, errors: 1, last_at: '2026-12-08T11:00:00+00:00', p95_ms: 1400 },
  ],
};

const ok = <T,>(data: T): Promise<Result<T>> => Promise.resolve({ ok: true, data });
const page = (requests: RequestRow[], next: string | null = null): Promise<Result<RequestsPage>> => ok({ requests, next });

/** A live stream the test drives: `send` pushes a frame to the open one. */
function liveStream() {
  let push: ((frame: StreamFrame<RequestRow>) => void) | null = null;
  const queries: LiveRequestsQuery[] = [];
  const signals: AbortSignal[] = [];
  const stream: LiveRequestsStream = (query, onFrame, signal) => {
    queries.push(query);
    signals.push(signal);
    push = onFrame;
    onFrame({ type: 'status', state: 'live' });
    return new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()));
  };
  return {
    stream: vi.fn(stream),
    queries,
    signals,
    send: async (frame: StreamFrame<RequestRow>) => {
      push?.(frame);
      await mounted!.flush();
    },
  };
}

function fakeApi(overrides: Partial<RequestsApi> = {}): RequestsApi {
  return {
    summary: vi.fn(() => ok(SUMMARY)),
    requests: vi.fn((q) =>
      q.before ? page([row('usr_a', 1)]) : page([row('usr_a', 3), row('svc', 2, { status: 503, trace_id: 'abc' })], 'cursor-1'),
    ),
    live: liveStream().stream,
    ...overrides,
  };
}

const tracesApi: TracesApi = {
  services: vi.fn(() => ok({ services: [], ui_url: null })),
  operations: vi.fn(() => ok({ operations: [] })),
  search: vi.fn(() => ok({ traces: [] })),
  trace: vi.fn(() => Promise.resolve({ ok: false as const, status: 404, reason: 'not found' })),
};

let mounted: Mounted | null = null;
beforeEach(() => {
  search = '';
  replace.mockClear();
  push.mockClear();
  localStorage.clear();
});
afterEach(async () => {
  await mounted?.unmount();
  mounted = null;
});

async function open(api: RequestsApi) {
  mounted = await mount(RequestsDashboard, { api, tracesApi });
  await mounted.flush();
  await mounted.flush();
  return mounted;
}

const tabs = (label: string) => [...document.querySelectorAll(`[role="tablist"][aria-label="${label}"] [role="tab"]`)];
const lastUrl = () => String(replace.mock.calls.at(-1)?.[0]);
const text = () => document.body.textContent ?? '';

describe('Requests page', () => {
  it('opens on the Overview: the title, the requests of the frame, its figures and its actors', async () => {
    const api = fakeApi();
    await open(api);

    expect(document.querySelector('h2')?.textContent).toBe('Requests');
    // The title first, the tabs under it (#2322).
    const [title, views] = ['h2', '[role="tablist"]'].map((selector) => document.querySelector(selector) as HTMLElement);
    expect(title.compareDocumentPosition(views) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(text()).toContain('3 requests');
    expect(tabs('Requests views').map((t) => t.textContent?.trim())).toEqual(['Overview', 'Requests', 'Actors']);
    const frame = vi.mocked(api.summary).mock.calls[0][0];
    expect(Date.parse(frame.until) - Date.parse(frame.since)).toBe(24 * 3_600_000);
    // Error rate, p95, then the timeline by status class and the two lists.
    expect(text()).toContain('33%');
    expect(text()).toContain('1.4 s');
    expect(document.querySelector('[aria-label="Timeline by status"]')).not.toBeNull();
    expect(document.querySelector('[data-last-requests]')?.textContent).toContain('/api/things/3');
    expect(document.querySelector('[data-active-actors]')?.textContent).toContain('Ada');
  });

  it('opens an actor from the Overview as its requests', async () => {
    await open(fakeApi());
    const ada = [...document.querySelectorAll('[data-active-actors] button')].find((b) => b.textContent === 'Ada') as HTMLButtonElement;
    await mounted!.click(ada);
    expect(lastUrl()).toBe('/settings/activity/requests?view=requests&actor=usr_a');
  });

  it('lists the requests of every actor, newest first, by name, and pages on with the cursor', async () => {
    search = 'view=requests';
    const api = fakeApi();
    await open(api);

    const rows = [...document.querySelectorAll('tr[data-request]')];
    expect(rows.map((r) => r.getAttribute('data-request'))).toEqual(['usr_a/3', 'svc/2']);
    expect(rows[0].textContent).toContain('Ada');
    expect(rows[1].textContent).toContain('503');
    const older = [...document.querySelectorAll('button')].find((b) => b.textContent === 'Load older') as HTMLButtonElement;
    await mounted!.click(older);
    await mounted!.flush();
    expect(vi.mocked(api.requests).mock.calls.at(-1)?.[0].before).toBe('cursor-1');
    expect(document.querySelectorAll('tr[data-request]')).toHaveLength(3);
  });

  it('narrows the requests to the URL actor and search, on the server', async () => {
    search = 'view=requests&actor=svc&q=things';
    const api = fakeApi();
    await open(api);
    const asked = vi.mocked(api.requests).mock.calls.find(([q]) => q.actor === 'svc');
    expect(asked?.[0].q).toBe('things');
    await mounted!.click(document.querySelector('[aria-label="Every actor (now svc)"]'));
    expect(lastUrl()).toBe('/settings/activity/requests?view=requests&q=things');
  });

  it('opens a request in the inspector: Request always, Trace once it names its trace', async () => {
    search = 'view=requests';
    await open(fakeApi());
    await mounted!.click(document.querySelector('tr[data-request="usr_a/3"]'));
    expect(lastUrl()).toBe('/settings/activity/requests?view=requests&request=usr_a%2F3');
    await mounted!.unmount();

    search = 'view=requests&request=usr_a%2F3';
    await open(fakeApi());
    await mounted!.flush();
    const inspector = document.querySelector('[aria-label="Selected request"]');
    expect(inspector?.textContent).toContain('req-3');
    expect(inspector?.querySelector('[data-fields]')?.textContent).toContain('10.0.0.1');
    expect(tabs('Request views').map((t) => t.textContent?.trim())).toEqual(['Request']);
    await mounted!.unmount();

    search = 'view=requests&request=svc%2F2';
    await open(fakeApi());
    await mounted!.flush();
    expect(tabs('Request views').map((t) => t.textContent?.trim())).toEqual(['Request', 'Trace']);
  });

  it("finds a linked request among its actor's requests when the page does not hold it", async () => {
    search = 'view=requests&request=svc%2Fworker%2F9';
    const api = fakeApi({
      requests: vi.fn((q) => (q.actor === 'svc/worker' ? page([row('svc/worker', 9)]) : page([row('usr_a', 3)]))),
    });
    await open(api);
    await mounted!.flush();
    expect(vi.mocked(api.requests).mock.calls.some(([q]) => q.actor === 'svc/worker')).toBe(true);
    expect(document.querySelector('[aria-label="Selected request"]')?.textContent).toContain('/api/things/9');
  });

  it('lists the actors of the frame as a database, an actor opening its requests', async () => {
    search = 'view=actors';
    await open(fakeApi());
    await mounted!.flush();
    expect(text()).toContain('2 actors');
    const ada = [...document.querySelectorAll('[data-actors] tr')].find((r) => r.textContent?.includes('Ada')) as HTMLElement;
    await mounted!.click(ada);
    expect(lastUrl()).toBe('/settings/activity/requests?view=requests&actor=usr_a');
  });

  it("has one Refresh, an icon, and Live right-most in the page's corner, as Activity", async () => {
    search = 'view=requests';
    const api = fakeApi();
    await open(api);

    const actions = [...document.querySelectorAll('[data-page-actions] > *')];
    expect(actions.at(-1)?.getAttribute('data-live')).toBe('live');
    expect(actions.at(-2)?.getAttribute('aria-label')).toBe('Refresh');
    expect(document.querySelectorAll('[aria-label="Refresh"]')).toHaveLength(1);
    expect([...document.querySelectorAll('button')].some((b) => b.textContent?.trim() === 'Refresh')).toBe(false);
    // Refresh reads the frame and the requests again.
    const reads = vi.mocked(api.requests).mock.calls.length;
    await mounted!.click(document.querySelector('[data-page-actions] [aria-label="Refresh"]'));
    await mounted!.flush();
    expect(api.summary).toHaveBeenCalledTimes(2);
    expect(vi.mocked(api.requests).mock.calls.slice(reads).some(([q]) => q.limit === 100)).toBe(true);
  });

  it('lists the requests without a frame of their own: the bar, then the table', async () => {
    search = 'view=requests';
    await open(fakeApi());
    const section = document.querySelector('[data-requests]');
    expect(section?.className).toBe('activity-requests-db');
    expect(section?.querySelector('[role="toolbar"]')?.className).toBe('activity-requests-bar');
  });

  it('adds the requests recorded from now on, narrowed by the server, on top of the table', async () => {
    search = 'view=requests&actor=usr_a&q=things';
    const live = liveStream();
    await open(fakeApi({ live: live.stream }));

    expect(live.queries[0]).toMatchObject({ actor: 'usr_a', q: 'things', after: '2026-12-08T11:30:00+00:00' });
    await live.send({ type: 'events', events: [row('usr_a', 4, { at: '2026-12-08T11:40:00+00:00' })], dropped: 0 });
    expect([...document.querySelectorAll('tr[data-request]')].map((r) => r.getAttribute('data-request'))).toEqual([
      'usr_a/4',
      'usr_a/3',
      'svc/2',
    ]);
  });

  it('pauses: the stream closes, and Live opens one from the newest request held', async () => {
    search = 'view=requests';
    const live = liveStream();
    await open(fakeApi({ live: live.stream }));
    await live.send({ type: 'events', events: [row('usr_a', 9, { at: '2026-12-08T11:45:00+00:00' })], dropped: 0 });

    const toggle = document.querySelector('[data-live]') as HTMLButtonElement;
    await mounted!.click(toggle);
    expect(live.signals[0].aborted).toBe(true);
    expect(toggle.getAttribute('data-live')).toBe('paused');
    await mounted!.click(toggle);
    expect(live.queries).toHaveLength(2);
    expect(live.queries[1].after).toBe('2026-12-08T11:45:00+00:00');
  });

  it('counts live requests into the Overview and its last requests, each once, without reading again', async () => {
    const live = liveStream();
    const api = fakeApi({ live: live.stream });
    await open(api);
    const kpis = () => document.querySelector('[aria-label="Figures"]')?.textContent ?? '';
    expect(kpis()).toContain('Requests3');

    const fresh = row('svc', 7, { status: 502, at: '2026-12-08T11:50:00+00:00', path: '/api/fresh' });
    await live.send({ type: 'events', events: [row('usr_a', 3), fresh], dropped: 0 });
    await live.send({ type: 'events', events: [fresh], dropped: 0 });

    expect(kpis()).toContain('Requests4');
    expect(kpis()).toContain('50%');
    expect(document.querySelector('[data-last-requests]')?.textContent).toContain('/api/fresh');
    expect(api.summary).toHaveBeenCalledTimes(1);
  });

  it('offers no Live on Actors, and none to a frame that does not end now', async () => {
    search = 'view=actors';
    await open(fakeApi());
    expect(document.querySelector('[data-live]')).toBeNull();
    expect(document.querySelector('[data-page-actions] [aria-label="Refresh"]')).not.toBeNull();

    await mounted!.unmount();
    search = 'view=requests&offset=1';
    const live = liveStream();
    await open(fakeApi({ live: live.stream }));
    const toggle = document.querySelector('[data-page-actions] [data-live]') as HTMLButtonElement;
    expect(toggle.disabled).toBe(true);
    expect(toggle.title).toBe('Live follows the present: go back to now');
    expect(live.queries).toHaveLength(0);
  });

  it('says the log took too long to read, on every tab, and offers the next shorter frame', async () => {
    const slow = () => Promise.resolve({ ok: false as const, status: 504, reason: 'too long' });
    for (const view of ['overview', 'requests', 'actors']) {
      search = `view=${view}`;
      await open(fakeApi({ summary: vi.fn(slow), requests: vi.fn(slow) }));
      expect(text()).toContain('The request log took too long to read');
      expect(text()).not.toContain('cannot be read');
      const shorter = document.querySelector('[data-action="shorter-frame"]') as HTMLButtonElement;
      expect(shorter.textContent).toBe('Show 12 h');
      shorter.click();
      expect(lastUrl()).toContain('window=12');
      await mounted!.unmount();
      mounted = null;
    }
  });

  it('offers no shorter frame than the shortest, and gives the reason of another failure', async () => {
    search = 'window=1';
    await open(fakeApi({ summary: vi.fn(() => Promise.resolve({ ok: false as const, status: 504, reason: 'too long' })) }));
    expect(text()).toContain('The request log took too long to read');
    expect(document.querySelector('[data-action="shorter-frame"]')).toBeNull();
    await mounted!.unmount();

    await open(fakeApi({ summary: vi.fn(() => Promise.resolve({ ok: false as const, status: 503, reason: 'down' })) }));
    expect(text()).toContain('The request log cannot be read: down');
  });

  it('tells someone without access that the request log is not theirs to read', async () => {
    await open(fakeApi({ summary: vi.fn(() => Promise.resolve({ ok: false as const, status: 403, reason: 'Forbidden' })) }));
    expect(text()).toContain('The request log is not yours to read');
  });
});
