// @vitest-environment jsdom
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Result } from '@/app/settings/system/data/data-api';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import type { TracesApi } from '@/app/settings/system/traces/traces-api';
import { mount, type Mounted } from '@/lib/testing/mount';
import { useAuthStore } from '@/stores/auth';
import type { ActivityApi } from './activity-api';
import { ActivityDashboard } from './activity-dashboard';
import { noFacets, withFacet } from './activity-facets';
import type { LiveFrame, LiveQuery, LiveStream } from './activity-live';
import type { EventSummary, EventTypeRow } from './activity-types';

let search = '';
const replace = vi.fn();
const push = vi.fn();
vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace, push }),
  usePathname: () => '/settings/activity',
  useSearchParams: () => new URLSearchParams(search),
}));

// The graph draws on a canvas jsdom has not: a stand-in that counts its nodes and offers each
// process to click, as a node of the canvas does.
vi.mock('@/app/settings/system/events/event-graph-canvas', () => ({
  EventGraphCanvas: ({
    model,
    onPickProcess,
    toolbar = true,
    slicer = 'bottom',
  }: {
    model: { nodes: { id: string; isProcess: boolean }[] };
    onPickProcess: (uri: string) => void;
    toolbar?: boolean;
    slicer?: 'top' | 'bottom';
  }) =>
    createElement(
      'div',
      { 'data-graph': '', 'data-toolbar': String(toolbar), 'data-slicer': slicer },
      `${model.nodes.length} nodes`,
      ...model.nodes
        .filter((node) => node.isProcess)
        .map((node) =>
          createElement('button', { key: node.id, type: 'button', 'data-node': node.id, onClick: () => onPickProcess(node.id) }, node.id),
        ),
    ),
}));

const KV = 'http://ontology.naas.ai/abi/keyvalue/KeyValueSet';
const BUS_ERROR = 'http://ontology.naas.ai/abi/bus/BusError';

const TYPES: EventTypeRow[] = [
  { uri: BUS_ERROR, label: 'BusError', service: 'bus', count: 1, last_at: '2026-12-08T11:00:00+00:00', registered: true },
  { uri: KV, label: 'KeyValueSet', service: 'keyvalue', count: 3, last_at: '2026-12-08T11:30:00+00:00', registered: true },
];

const event = (n: number, fields: Partial<PlatformEvent> = {}): PlatformEvent => ({
  _uri: `http://ontology.naas.ai/abi/event/${n}`,
  _class_uri: KV,
  _seq: n,
  _stored_at: '2026-12-08T11:30:00+00:00',
  created_at: '2026-12-08T11:30:00+00:00',
  actor_user_id: 'usr_a',
  key: `k${n}`,
  ...fields,
});

const SUMMARY: EventSummary = {
  since: '2026-12-07T12:00:00+00:00',
  until: '2026-12-08T12:00:00+00:00',
  bucket_seconds: 1800,
  total: 4,
  actors: 1,
  errors: 1,
  truncated: false,
  services: [
    { service: 'keyvalue', count: 3 },
    { service: 'bus', count: 1 },
  ],
  timeline: [
    { at: '2026-12-08T11:00:00+00:00', counts: { bus: 1 } },
    { at: '2026-12-08T11:30:00+00:00', counts: { keyvalue: 3 } },
  ],
  top_actors: [{ actor: 'usr_a', name: 'Ada', count: 3, last_at: '2026-12-08T11:30:00+00:00' }],
  types: [],
  facets: {
    actors: [{ actor: 'usr_a', name: 'Ada', count: 3 }],
    workspaces: [{ workspace: 'w1', name: 'Research', count: 3 }],
  },
};

const ok = <T,>(data: T): Promise<Result<T>> => Promise.resolve({ ok: true, data });

/** A live stream the test drives: `send` pushes a frame to the open one. */
function liveStream() {
  let push: ((frame: LiveFrame) => void) | null = null;
  const queries: LiveQuery[] = [];
  const signals: AbortSignal[] = [];
  const stream: LiveStream = (query, onFrame, signal) => {
    queries.push(query);
    signals.push(signal);
    push = onFrame;
    onFrame({ type: 'status', state: 'live', seq: 2 });
    return new Promise<void>((resolve) => signal.addEventListener('abort', () => resolve()));
  };
  return {
    stream: vi.fn(stream),
    queries,
    signals,
    send: async (frame: LiveFrame) => {
      push?.(frame);
      await mounted!.flush();
    },
  };
}

function fakeApi(overrides: Partial<ActivityApi> = {}): ActivityApi {
  return {
    summary: vi.fn(() => ok(SUMMARY)),
    events: vi.fn(() => ok([event(2), event(1, { _class_uri: BUS_ERROR, trace_id: 'abc' })])),
    types: vi.fn(() => ok(TYPES)),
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

async function open(api: ActivityApi) {
  mounted = await mount(ActivityDashboard, { api, tracesApi });
  await mounted.flush();
  await mounted.flush();
  return mounted;
}

/** The page opens Paused: Live, in its header, starts the stream. */
async function goLive() {
  await mounted!.click(document.querySelector('[data-page-actions] [data-live]'));
  await mounted!.flush();
}

const tabs = (label: string) => [...document.querySelectorAll(`[role="tablist"][aria-label="${label}"] [role="tab"]`)];
const tab = (list: string, name: string) =>
  tabs(list).find((t) => t.textContent?.trim() === name) as HTMLButtonElement;
const lastUrl = () => String(replace.mock.calls.at(-1)?.[0]);
const text = () => document.body.textContent ?? '';

describe('Activity page', () => {
  it('opens on the Overview under one header: the title, the number of event types, the tabs', async () => {
    const api = fakeApi();
    await open(api);

    expect(document.querySelector('h2')?.textContent).toBe('Activity');
    // The title first, the tabs under it (#2322).
    const [title, views] = ['h2', '[role="tablist"]'].map((selector) => document.querySelector(selector) as HTMLElement);
    expect(title.compareDocumentPosition(views) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(text()).toContain('2 event types');
    expect(tabs('Activity views').map((t) => t.textContent?.trim())).toEqual(['Overview', 'Events', 'Types']);
    expect(tab('Activity views', 'Overview').getAttribute('aria-selected')).toBe('true');
    // The last 24 h, every type.
    const frame = vi.mocked(api.summary).mock.calls[0][0];
    expect(Date.parse(frame.until) - Date.parse(frame.since)).toBe(24 * 3_600_000);
    expect(frame.type).toBe('');
  });

  it("shows the frame's figures, its timeline by service, its last events and most active actors", async () => {
    await open(fakeApi());

    const kpis = document.querySelector('[aria-label="Figures"]')?.textContent ?? '';
    expect(kpis).toContain('Events4');
    expect(kpis).toContain('Actors1');
    expect(kpis).toContain('Errors1');
    expect(document.querySelectorAll('[data-timeline] [data-service]')).toHaveLength(2);
    expect(document.querySelector('[aria-label="Services"]')?.textContent).toContain('keyvalue · 3');
    expect(document.querySelector('[data-last-events]')?.textContent).toContain('KeyValueSet');
    expect(document.querySelector('[data-active-actors]')?.textContent).toContain('Ada');
  });

  it('keeps the frame in the URL: its window, how far back, and its type', async () => {
    await open(fakeApi());

    await mounted!.click(tab('Frame', '6 h'));
    expect(lastUrl()).toBe('/settings/activity?window=6');
    await mounted!.click(document.querySelector('[aria-label="Back one window"]'));
    expect(lastUrl()).toBe('/settings/activity?offset=1');
    await mounted!.select(document.querySelector('[aria-label="Activity frame"] select'), KV);
    expect(lastUrl()).toBe(`/settings/activity?type=${encodeURIComponent(KV)}`);
  });

  it("opens an actor's events and a last event in Events", async () => {
    await open(fakeApi());

    await mounted!.click([...document.querySelectorAll('[data-active-actors] button')][0]);
    expect(lastUrl()).toBe('/settings/activity?view=events&actor=usr_a');
    await mounted!.click([...document.querySelectorAll('[data-last-events] button')][0]);
    expect(lastUrl()).toBe(`/settings/activity?view=events&event=${encodeURIComponent(event(2)._uri)}`);
  });

  it('lists the events newest first as a database, and a row opens it', async () => {
    search = 'view=events';
    const api = fakeApi();
    await open(api);

    expect(vi.mocked(api.events).mock.calls[0][0]).toMatchObject({ facets: noFacets(), q: '' });
    const rows = [...document.querySelectorAll('[data-events] [data-event]')];
    expect(rows.map((r) => r.getAttribute('data-event'))).toEqual([event(2)._uri, event(1)._uri]);
    expect(document.querySelector('[data-events] table')?.textContent).toContain('usr_a');
    // A database page like Vectors and Datasets: no framed card around the view bar and table.
    expect(document.querySelector('[data-events]')?.className).toBe('activity-events-db');
    await mounted!.click(rows[1]);
    expect(lastUrl()).toBe(`/settings/activity?view=events&event=${encodeURIComponent(event(1)._uri)}`);
  });

  it("filters the events on the server with the URL's facets, which the bar shows", async () => {
    search = `view=events&type=${encodeURIComponent(BUS_ERROR)}&not_actor=usr_b`;
    const api = fakeApi();
    await open(api);

    const asked = vi.mocked(api.events).mock.calls.at(-1)![0];
    expect(asked.facets).toEqual({ ...withFacet(noFacets(), 'type', [BUS_ERROR]), actor: { any: [], none: ['usr_b'] } });
    expect(document.querySelector('[data-events] [aria-label="Filter"]')?.textContent).toContain('(2)');
    // Read again only when the filters change: the URL already says them.
    expect(replace).not.toHaveBeenCalled();
  });

  it("offers the frame's actors by name, and a filter picked goes to the URL", async () => {
    search = 'view=events';
    const api = fakeApi();
    await open(api);

    // The frame's summary offers the choices, not the events loaded.
    expect(vi.mocked(api.summary).mock.calls.at(-1)![0]).not.toHaveProperty('type');
    await mounted!.click(document.querySelector('[data-events] [aria-label="Filter"]'));
    const add = [...document.querySelectorAll('button')].find((b) => b.textContent?.includes('Add filter'));
    await mounted!.click(add ?? null);
    const [property, operator, value] = [...document.querySelectorAll('select')] as HTMLSelectElement[];
    expect([...property.options].map((o) => o.value)).toEqual(['type', 'service', 'actor', 'workspace']);
    expect([...operator.options].map((o) => o.value)).toEqual(['is', 'is_not']);
    expect([...value.options].map((o) => o.textContent)).toEqual(['Select a value…', 'Ada (usr_a)']);

    await mounted!.select(value, 'usr_a');
    expect(lastUrl()).toBe('/settings/activity?view=events&actor=usr_a');
  });

  it("narrows a visit with a link's filters, and never writes them into the saved view", async () => {
    // A type opened from Types (or an actor from the Overview): the link carries its filter.
    search = `view=events&type=${encodeURIComponent(BUS_ERROR)}`;
    await open(fakeApi());
    expect(document.querySelector('[data-events] [aria-label="Filter"]')?.textContent).toContain('(1)');
    const saved = JSON.parse(localStorage.getItem('nexus.activity.events.views.v1.platform') ?? '{}');
    expect(saved.views.every((view: { filters: unknown[] }) => view.filters.length === 0)).toBe(true);

    // Events opened again with no filter (the Overview's tab, say): every event.
    await mounted!.unmount();
    replace.mockClear();
    search = 'view=events';
    const api = fakeApi();
    await open(api);
    expect(vi.mocked(api.events).mock.calls.at(-1)![0]).toMatchObject({ facets: noFacets() });
    expect(replace).not.toHaveBeenCalled();
  });

  it('saves in the view a filter edited in its bar', async () => {
    search = 'view=events';
    await open(fakeApi());

    await mounted!.click(document.querySelector('[data-events] [aria-label="Filter"]'));
    const add = [...document.querySelectorAll('button')].find((b) => b.textContent?.includes('Add filter'));
    await mounted!.click(add ?? null);
    const value = [...document.querySelectorAll('select')][2] as HTMLSelectElement;
    await mounted!.select(value, 'usr_a');
    await mounted!.flush();

    const saved = JSON.parse(localStorage.getItem('nexus.activity.events.views.v1.platform') ?? '{}');
    const active = saved.views.find((view: { id: string }) => view.id === saved.activeViewId);
    expect(active.filters).toMatchObject([{ property: 'actor', operator: 'is', value: 'usr_a' }]);
  });

  it("opens on a plain link with the saved view's filters, written to the URL", async () => {
    localStorage.setItem(
      'nexus.activity.events.views.v1.platform',
      JSON.stringify({
        views: [
          {
            id: 'mine',
            name: 'Mine',
            type: 'table',
            visible: ['time', 'actor'],
            filters: [{ id: 'f1', property: 'workspace', operator: 'is', value: 'w1' }],
            sort: { property: 'seq', direction: 'desc' },
            groupBy: null,
          },
        ],
        activeViewId: 'mine',
      }),
    );
    search = 'view=events';
    await open(fakeApi());

    expect(lastUrl()).toBe('/settings/activity?view=events&workspace=w1');
  });

  it("opens the URL's event in the inspector: Fields, Payload, Graph, and Trace when it names one", async () => {
    search = `view=events&event=${encodeURIComponent(event(2)._uri)}`;
    await open(fakeApi());

    const inspector = document.querySelector('[aria-label="Selected event"]');
    expect(inspector?.textContent).toContain('KeyValueSet');
    expect(tabs('Event views').map((t) => t.textContent?.trim())).toEqual(['Fields', 'Payload', 'Graph']);
    expect(document.querySelector('[data-fields]')?.textContent).toContain('k2');

    await mounted!.click(tab('Event views', 'Graph'));
    await mounted!.flush();
    await mounted!.flush();
    expect(document.querySelector('[data-graph]')).not.toBeNull();

    await mounted!.click(inspector!.querySelector('[aria-label="Close"]'));
    expect(lastUrl()).toBe('/settings/activity?view=events');
  });

  it('shows the Trace tab of an event with a trace, and opens it in Traces', async () => {
    search = `view=events&event=${encodeURIComponent(event(1)._uri)}`;
    await open(fakeApi());

    expect(tabs('Event views').map((t) => t.textContent?.trim())).toEqual(['Fields', 'Payload', 'Graph', 'Trace']);
    await mounted!.click(tab('Event views', 'Trace'));
    await mounted!.flush();
    expect(tracesApi.trace).toHaveBeenCalledWith('abc');
  });

  it("opens an event's Fields on what authorized it, read from its trace (#1869)", async () => {
    search = `view=events&event=${encodeURIComponent(event(1)._uri)}`;
    const authorization = vi.fn(() =>
      ok({
        trace_id: 'abc',
        realizes: [],
        available: true,
        records: [
          {
            uri: 'http://ontology.naas.ai/abi/event/77',
            type: 'http://ontology.naas.ai/abi/ActionPerformed',
            decision: 'allowed' as const,
            action: 'nexus:PutFile',
            resource: 'abi:nexus:workspace/w1/nexus:file/a',
            outcome: 'performed',
            reason: 'allow',
            policy_id: 'pol_1',
            statement_index: 0,
            statement_sid: null,
            principal_id: 'usr_a',
            match: 'trace' as const,
          },
        ],
      }),
    );
    await open(fakeApi({ authorization }));

    expect(authorization).toHaveBeenCalledWith(expect.objectContaining({ trace_id: 'abc', event_type: BUS_ERROR }));
    const block = document.querySelector('[aria-label="Selected event"] [data-authorized-by]');
    expect(block?.textContent).toContain('nexus:PutFile');
    expect(block?.querySelector('a[data-link="policy"]')?.getAttribute('href')).toBe('/settings/access/policies/pol_1');
    // Opening IAM's record opens it in the inspector, by its IRI.
    await mounted!.click(block!.querySelector('[data-link="record"]'));
    expect(lastUrl()).toBe(`/settings/activity?view=events&event=${encodeURIComponent('http://ontology.naas.ai/abi/event/77')}`);
  });

  it('lists the types as a database, and a type opens its events', async () => {
    search = 'view=types';
    await open(fakeApi());

    expect(text()).toContain('BusError');
    expect(text()).toContain('KeyValueSet');
    const cell = [...document.querySelectorAll('[data-types] *')].find(
      (el) => el.children.length === 0 && el.textContent === 'KeyValueSet',
    );
    await mounted!.click(cell!);
    expect(lastUrl()).toBe(`/settings/activity?view=events&type=${encodeURIComponent(KV)}`);
  });

  it('adds the events stored from now on, filtered by the server, on top of the Events table', async () => {
    search = `view=events&actor=usr_a`;
    const live = liveStream();
    await open(fakeApi({ live: live.stream }));
    await goLive();

    expect(live.queries[0]).toMatchObject({ facets: withFacet(noFacets(), 'actor', ['usr_a']), q: '', afterSeq: 2 });
    expect(document.querySelector('[data-live]')?.getAttribute('data-live')).toBe('live');
    await live.send({ type: 'events', events: [event(3)], dropped: 0 });
    const rows = [...document.querySelectorAll('[data-events] [data-event]')].map((r) => r.getAttribute('data-event'));
    expect(rows).toEqual([event(3)._uri, event(2)._uri, event(1)._uri]);
  });

  it('opens Paused: no stream until Live is clicked', async () => {
    search = 'view=events';
    const live = liveStream();
    await open(fakeApi({ live: live.stream }));

    const toggle = document.querySelector('[data-page-actions] [data-live]') as HTMLButtonElement;
    expect(toggle.getAttribute('data-live')).toBe('paused');
    expect(toggle.textContent).toContain('Paused');
    expect(live.stream).not.toHaveBeenCalled();

    await goLive();
    expect(live.stream).toHaveBeenCalledTimes(1);
    expect(toggle.getAttribute('data-live')).toBe('live');
  });

  it('pauses: the stream closes, and Live opens one from the newest event held', async () => {
    search = 'view=events';
    const live = liveStream();
    await open(fakeApi({ live: live.stream }));
    await goLive();
    await live.send({ type: 'events', events: [event(5)], dropped: 0 });

    const toggle = document.querySelector('[data-live]') as HTMLButtonElement;
    await mounted!.click(toggle);
    expect(live.signals[0].aborted).toBe(true);
    expect(toggle.getAttribute('data-live')).toBe('paused');
    expect(toggle.textContent).toContain('Paused');

    await mounted!.click(toggle);
    expect(live.queries).toHaveLength(2);
    expect(live.queries[1].afterSeq).toBe(5);
  });

  it('counts live events into the Overview and its last events, without reading again', async () => {
    const live = liveStream();
    const api = fakeApi({ live: live.stream });
    await open(api);
    await goLive();
    const kpis = () => document.querySelector('[aria-label="Figures"]')?.textContent ?? '';
    expect(kpis()).toContain('Events4');

    await live.send({
      type: 'events',
      events: [event(3, { _class_uri: BUS_ERROR, created_at: '2026-12-08T11:31:00+00:00', key: 'fresh' })],
      dropped: 0,
    });

    expect(kpis()).toContain('Events5');
    expect(kpis()).toContain('Errors2');
    expect(document.querySelector('[data-last-events]')?.textContent).toContain('BusError');
    expect(api.summary).toHaveBeenCalledTimes(1);
  });

  it('falls back to Refresh when live is unavailable', async () => {
    search = 'view=events';
    const api = fakeApi({ live: vi.fn(() => Promise.reject(new Error('HTTP 502'))) });
    await open(api);
    await goLive();

    const toggle = document.querySelector('[data-live]') as HTMLButtonElement;
    expect(toggle.getAttribute('data-live')).toBe('unavailable');
    expect(toggle.title).toContain('HTTP 502');
    const reads = vi.mocked(api.events).mock.calls.length;
    await mounted!.click(toggle);
    await mounted!.flush();
    expect(vi.mocked(api.events).mock.calls.length).toBe(reads + 1);
  });

  it("puts Live in the page's top-right corner, Refresh just left of it", async () => {
    search = 'view=events';
    await open(fakeApi());

    const actions = [...document.querySelectorAll('[data-page-actions] > *')];
    expect(actions.at(-1)?.getAttribute('data-live')).toBe('paused');
    expect(actions.at(-2)?.getAttribute('aria-label')).toBe('Refresh');
    // One Live for the page: the tabs carry none of their own.
    expect(document.querySelectorAll('[data-live]')).toHaveLength(1);
    expect(document.querySelector('[data-events] [data-live]')).toBeNull();
  });

  it('pauses Events and its Graph view alike from the one Live', async () => {
    search = 'view=events';
    const live = liveStream();
    await open(fakeApi({ live: live.stream }));
    await goLive();

    await mounted!.click(document.querySelector('[data-page-actions] [data-live]'));
    expect(live.signals[0].aborted).toBe(true);

    await mounted!.unmount();
    search = 'view=graph';
    const graphLive = liveStream();
    await open(fakeApi({ live: graphLive.stream }));
    await goLive();
    await mounted!.click(document.querySelector('[data-page-actions] [data-live]'));
    expect(graphLive.signals[0].aborted).toBe(true);
    expect(document.querySelector('[data-page-actions] [data-live]')?.getAttribute('data-live')).toBe('paused');
  });

  it('offers no Live on Types, and none to a frame that does not end now', async () => {
    search = 'view=types';
    await open(fakeApi());
    expect(document.querySelector('[data-live]')).toBeNull();
    expect(document.querySelector('[data-page-actions] [aria-label="Refresh"]')).not.toBeNull();

    await mounted!.unmount();
    search = 'offset=1';
    await open(fakeApi());
    const toggle = document.querySelector('[data-page-actions] [data-live]') as HTMLButtonElement;
    expect(toggle.disabled).toBe(true);
    expect(toggle.title).toBe('Live follows the present: go back to now');
  });

  it('says so, with the kit, when the event log is not theirs to read', async () => {
    await open(fakeApi({ types: vi.fn(() => Promise.resolve({ ok: false as const, status: 403, reason: 'Forbidden' })) }));

    expect(text()).toContain('The event log is not yours to read');
    expect(document.querySelector('[data-overview]')).toBeNull();
  });

  it('starts over for another person', async () => {
    const api = fakeApi();
    useAuthStore.setState({ user: { id: 'usr_one', email: 'one@example.com', name: 'One', createdAt: new Date(0) } });
    await open(api);
    expect(api.types).toHaveBeenCalledTimes(1);

    useAuthStore.setState({ user: { id: 'usr_two', email: 'two@example.com', name: 'Two', createdAt: new Date(0) } });
    await mounted!.flush();
    expect(api.types).toHaveBeenCalledTimes(2);
  });
});

describe('Activity › Events › Graph', () => {
  const STORE = 'nexus.activity.events.views.v1.platform';
  const nodes = () => [...document.querySelectorAll('[data-activity-graph] [data-node]')].map((n) => n.getAttribute('data-node'));
  const viewTab = (name: string) =>
    [...document.querySelectorAll('[data-events] button')].find((b) => b.textContent?.trim() === name) as HTMLButtonElement | undefined;
  const saved = () => JSON.parse(localStorage.getItem(STORE) ?? '{}');
  const savedView = (id: string, name: string, type: string) => ({
    id,
    name,
    type,
    visible: ['time', 'actor'],
    filters: [],
    sort: { property: 'seq', direction: 'desc' },
    groupBy: null,
  });

  it('is a view of Events, picked from its bar, not a tab of the page', async () => {
    search = 'view=events';
    await open(fakeApi());

    expect(tab('Activity views', 'Graph')).toBeUndefined();
    expect(document.querySelector('[data-activity-graph]')).toBeNull();
    await mounted!.click(viewTab('Graph')!);
    await mounted!.flush();
    expect(document.querySelector('[data-events] [data-activity-graph] [data-graph]')).not.toBeNull();
    expect(nodes()).toEqual(expect.arrayContaining([event(2)._uri, event(1)._uri]));
    // It draws the events, it does not list them: Sort, Group and Properties are shown, disabled;
    // Filter and search stay, and narrow what it draws (#1937).
    const filter = document.querySelector<HTMLButtonElement>('[data-events] [aria-label="Filter"]');
    expect(filter?.disabled).toBe(false);
    for (const tool of ['Sort', 'Group', 'Properties']) {
      const button = document.querySelector<HTMLButtonElement>(`[data-events] [aria-label="${tool}"]`);
      expect(button, tool).not.toBeNull();
      expect(button?.disabled, tool).toBe(true);
    }
    // The bar's filter is the graph's: no search or filters of its own; its time range on top.
    const graph = document.querySelector('[data-events] [data-activity-graph] [data-graph]');
    expect(graph?.getAttribute('data-toolbar')).toBe('false');
    expect(graph?.getAttribute('data-slicer')).toBe('top');
    // What it drew is said below it, centred, before the older events (#1942).
    const view = document.querySelector('[data-events] [data-activity-graph]')!;
    const count = view.querySelector('[data-graph-count]');
    expect(count?.textContent).toMatch(/processes drawn/);
    expect(graph!.compareDocumentPosition(count!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Its filters are the view's, in the URL, as any view's.
    expect(replace).not.toHaveBeenCalled();
  });

  it("opens an old Graph tab link on Events' Graph view, its filters narrowing the visit", async () => {
    search = 'view=graph&actor=usr_a';
    const api = fakeApi();
    await open(api);

    expect(tab('Activity views', 'Events').getAttribute('aria-selected')).toBe('true');
    expect(vi.mocked(api.events).mock.calls.at(-1)![0]).toMatchObject({ facets: withFacet(noFacets(), 'actor', ['usr_a']), q: '' });
    expect(document.querySelector('[data-events] [data-activity-graph] [data-graph]')).not.toBeNull();
    expect(document.querySelector('[data-events] [aria-label="Filter"]')?.textContent).toContain('(1)');
    // The URL says Events now, the filter kept; the saved view keeps none.
    expect(lastUrl()).toBe('/settings/activity?view=events&actor=usr_a');
    const graph = saved().views.find((view: { type: string }) => view.type === 'graph');
    expect(saved().activeViewId).toBe(graph.id);
    expect(graph.filters).toEqual([]);
  });

  it('opens a process clicked in the graph in the inspector, beside the graph', async () => {
    search = 'view=graph';
    await open(fakeApi());
    expect(lastUrl()).toBe('/settings/activity?view=events');

    await mounted!.click(document.querySelector(`[data-activity-graph] [data-node="${event(1)._uri}"]`));
    expect(lastUrl()).toBe(`/settings/activity?view=events&event=${encodeURIComponent(event(1)._uri)}`);

    // The link, opened again: the Graph view (the one saved active), the event in the inspector.
    await mounted!.unmount();
    search = `view=events&event=${encodeURIComponent(event(1)._uri)}`;
    await open(fakeApi());
    expect(document.querySelector('[data-activity-graph] [data-graph]')).not.toBeNull();
    expect(document.querySelector('[aria-label="Selected event"]')?.textContent).toContain('BusError');

    // An old link with its event opens both too.
    await mounted!.unmount();
    localStorage.clear();
    search = `view=graph&event=${encodeURIComponent(event(1)._uri)}`;
    await open(fakeApi());
    expect(document.querySelector('[data-activity-graph] [data-graph]')).not.toBeNull();
    expect(document.querySelector('[aria-label="Selected event"]')?.textContent).toContain('BusError');
    expect(lastUrl()).toBe(`/settings/activity?view=events&event=${encodeURIComponent(event(1)._uri)}`);
  });

  it('adds the events stored from now on to the graph, live', async () => {
    search = 'view=graph';
    const live = liveStream();
    await open(fakeApi({ live: live.stream }));
    await goLive();
    expect(nodes()).toHaveLength(2);

    await live.send({ type: 'events', events: [event(3)], dropped: 0 });
    expect(nodes()).toHaveLength(3);
    expect(live.queries.at(-1)).toMatchObject({ facets: noFacets(), q: '' });
  });

  it('adds a Graph view to the views a browser saved before, once, keeping them and the active one', async () => {
    localStorage.setItem(
      STORE,
      JSON.stringify({ views: [savedView('mine', 'Mine', 'table'), savedView('feed', 'Feed', 'list')], activeViewId: 'feed' }),
    );
    search = 'view=events';
    await open(fakeApi());

    expect(saved().views.map((view: { name: string; type: string }) => [view.name, view.type])).toEqual([
      ['Mine', 'table'],
      ['Feed', 'list'],
      ['Graph', 'graph'],
    ]);
    expect(saved().activeViewId).toBe('feed');
    expect(saved().version).toBe(2);
    expect(document.querySelector('[data-activity-graph]')).toBeNull();

    // Removed since, it does not come back.
    await mounted!.unmount();
    localStorage.setItem(STORE, JSON.stringify({ ...saved(), views: saved().views.slice(0, 2) }));
    await open(fakeApi());
    expect(saved().views.map((view: { name: string }) => view.name)).toEqual(['Mine', 'Feed']);
    expect(viewTab('Graph')).toBeUndefined();
  });

  it('opens an old Graph tab link on a Graph view of its own when theirs was removed', async () => {
    localStorage.setItem(STORE, JSON.stringify({ views: [savedView('mine', 'Mine', 'table')], activeViewId: 'mine', version: 2 }));
    search = 'view=graph';
    await open(fakeApi());

    expect(document.querySelector('[data-activity-graph] [data-graph]')).not.toBeNull();
    expect(saved().views.map((view: { name: string; type: string }) => [view.name, view.type])).toEqual([
      ['Mine', 'table'],
      ['Graph', 'graph'],
    ]);
  });
});

describe('its Administration filter (#1862, Access › Audit before)', () => {
  const ABI = 'http://ontology.naas.ai/abi/';
  const POLICY = `${ABI}iam/PolicyAttachmentChange`;
  const REVEAL = `${ABI}sysadmin/ResourceReveal`;
  const OTHER = `${ABI}AdminChange`;
  const ADMIN_TYPES: EventTypeRow[] = [
    { uri: OTHER, label: 'Other change', service: 'platform', count: 1, last_at: null, registered: true },
    { uri: POLICY, label: 'PolicyAttachmentChange', service: 'iam', count: 1, last_at: null, registered: true },
    { uri: REVEAL, label: 'ResourceReveal', service: 'sysadmin', count: 1, last_at: null, registered: true },
  ];
  const change = (seq: number, type: string, fields: Partial<PlatformEvent> = {}): PlatformEvent => ({
    _uri: `${ABI}event/${seq}`,
    _class_uri: type,
    _seq: seq,
    created_at: `2026-12-09T10:0${seq}:00+00:00`,
    actor_id: 'usr_1',
    operation: 'attach_policy',
    target_service: 'iam',
    resource_id: 'builtin.admin/usr_2',
    phase: 'succeeded',
    ...fields,
  });
  const adminApi = (overrides: Partial<ActivityApi> = {}) =>
    fakeApi({
      events: vi.fn(() =>
        ok([
          change(3, OTHER, { operation: 'put_set', target_service: 'keyvalue', resource_id: 'set-1' }),
          change(2, REVEAL, { operation: 'reveal', target_service: 'secret', resource_id: 'API_TOKEN' }),
          change(1, POLICY, { phase: 'failed', error_type: 'PermissionDeniedError' }),
        ]),
      ),
      types: vi.fn(() => ok(ADMIN_TYPES)),
      ...overrides,
    });
  const filter = () => document.querySelector('[data-page-actions] [data-admin-filter]') as HTMLButtonElement;
  const headers = () => [...document.querySelectorAll('[data-events] table thead th')].map((th) => th.textContent?.trim() ?? '');
  const rows = () => [...document.querySelectorAll('[data-events] table tbody tr')].map((tr) => tr.textContent ?? '');

  it('is off on the whole log, in the header beside Refresh and Live', async () => {
    search = 'view=events';
    await open(fakeApi());
    expect(filter().getAttribute('aria-pressed')).toBe('false');
    expect(filter().textContent).toContain('Administration');
    expect(document.querySelector('[data-scope]')?.getAttribute('data-scope')).toBe('platform');
  });

  it('turns on from the header: scope=admin in the URL, the types picked and the event open dropped', async () => {
    search = `view=events&type=${encodeURIComponent(KV)}&actor=usr_a&event=e1`;
    await open(fakeApi());
    await mounted!.click(filter());
    expect(lastUrl()).toBe('/settings/activity?view=events&scope=admin&actor=usr_a');
  });

  it("reads the changes in their own table, newest first: changed service, operation, resource, outcome", async () => {
    search = 'view=events&scope=admin';
    await open(adminApi());

    expect(filter().getAttribute('aria-pressed')).toBe('true');
    expect(document.querySelector('[data-scope]')?.getAttribute('data-scope')).toBe('admin');
    expect(headers().filter(Boolean)).toEqual(['Type', 'Time', 'Actor', 'Service', 'Changed service', 'Operation', 'Resource', 'Outcome']);
    const shown = rows();
    expect(shown[0]).toContain('Other change');
    expect(shown[0]).toContain('put_set');
    expect(shown[1]).toContain('API_TOKEN');
    expect(shown[2]).toContain('failed (PermissionDeniedError)');
    expect(document.querySelector('[data-events]')?.textContent).toContain('3 changes');
    // Its views are saved apart from the whole log's.
    expect(localStorage.getItem('nexus.activity.events.views.v1.admin')).not.toBeNull();
    expect(localStorage.getItem('nexus.activity.events.views.v1.platform')).toBeNull();
  });

  it('turns off back to the whole log, its other filters kept', async () => {
    search = 'view=events&scope=admin&actor=usr_a';
    await open(adminApi());
    await mounted!.click(filter());
    expect(lastUrl()).toBe('/settings/activity?view=events&actor=usr_a');
  });

  it('says so, with the kit, when the administration changes are not theirs to read', async () => {
    search = 'view=events&scope=admin';
    await open(adminApi({ types: vi.fn(() => Promise.resolve({ ok: false as const, status: 403, reason: 'Forbidden' })) }));
    expect(text()).toContain('The administration changes are not yours to read');
  });
});
