// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Result } from '@/app/settings/system/data/data-api';
import type { TracesApi } from '@/app/settings/system/traces/traces-api';
import { mount, type Mounted } from '@/lib/testing/mount';
import type { RequestsApi } from './requests-api';
import { RequestsDashboard } from './requests-dashboard';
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

function fakeApi(overrides: Partial<RequestsApi> = {}): RequestsApi {
  return {
    summary: vi.fn(() => ok(SUMMARY)),
    requests: vi.fn((q) =>
      q.before ? page([row('usr_a', 1)]) : page([row('usr_a', 3), row('svc', 2, { status: 503, trace_id: 'abc' })], 'cursor-1'),
    ),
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
    expect(text()).toContain('3 requests');
    expect(tabs('Requests views').map((t) => t.textContent?.trim())).toEqual(['Overview', 'Requests', 'Actors']);
    const frame = vi.mocked(api.summary).mock.calls[0][0];
    expect(Date.parse(frame.until) - Date.parse(frame.since)).toBe(24 * 3_600_000);
    // Error rate, p95, then the timeline by status class and the two lists.
    expect(text()).toContain('33 %');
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

  it('tells someone without access that the request log is not theirs to read', async () => {
    await open(fakeApi({ summary: vi.fn(() => Promise.resolve({ ok: false as const, status: 403, reason: 'Forbidden' })) }));
    expect(text()).toContain('The request log is not yours to read');
  });
});
