import { describe, expect, it, vi } from 'vitest';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { createActivityApi, eventsPath } from './activity-api';
import { noFacets, withFacet } from './activity-facets';
import {
  actionFacts,
  activityLocation,
  activityQuery,
  eventActor,
  eventFields,
  eventTraceId,
  frameBounds,
  framePeriod,
  isDenialType,
  isErrorType,
  locationType,
  seriesIndex,
  timelineBars,
  typeLabel,
  typeService,
} from './activity-model';
import { testTranslator } from '@/i18n/testing';

const t = testTranslator('en');
import type { EventSummary } from './activity-types';

const KV = 'http://ontology.naas.ai/abi/keyvalue/KeyValueSet';
const BUS_ERROR = 'http://ontology.naas.ai/abi/bus/BusError';

const event = (fields: Partial<PlatformEvent> = {}): PlatformEvent => ({
  _uri: 'http://ontology.naas.ai/abi/e1',
  _class_uri: KV,
  _seq: 7,
  _stored_at: '2026-12-08T10:00:00+00:00',
  ...fields,
});

describe('the Activity location', () => {
  it('opens on the Overview of the last 24 h, every type', () => {
    expect(activityLocation(new URLSearchParams())).toEqual({
      view: 'overview',
      scope: 'platform',
      facets: noFacets(),
      q: '',
      event: null,
      window: '24',
      offset: 0,
    });
  });

  it('reads the view, filters, frame and open event, and drops what it does not know', () => {
    const at = activityLocation(
      new URLSearchParams(`view=events&type=${encodeURIComponent(KV)}&actor=usr_1&actor=usr_2&not_service=bus&q=x&window=6&offset=2&event=e1`),
    );
    expect(at).toEqual({
      view: 'events',
      scope: 'platform',
      facets: {
        ...noFacets(),
        type: { any: [KV], none: [] },
        actor: { any: ['usr_1', 'usr_2'], none: [] },
        service: { any: [], none: ['bus'] },
      },
      q: 'x',
      event: 'e1',
      window: '6',
      offset: 2,
    });
    // The Overview reads the first type.
    expect(locationType(at)).toBe(KV);
    expect(activityLocation(new URLSearchParams('view=feed&window=7&offset=-1'))).toMatchObject({
      view: 'overview',
      window: '24',
      offset: 0,
    });
  });

  it('opens an old Graph tab link on Events, never writing it back', () => {
    const at = activityLocation(new URLSearchParams('view=graph&actor=usr_1&event=e1'));
    expect(at).toMatchObject({ view: 'events', graph: true, event: 'e1' });
    expect(activityQuery(at)).toBe('view=events&actor=usr_1&event=e1');
    expect(activityLocation(new URLSearchParams('view=events'))).not.toHaveProperty('graph');
  });

  it('reads and writes the Administration filter as scope=admin, anything else as the whole log', () => {
    const at = activityLocation(new URLSearchParams('view=events&scope=admin&actor=usr_1'));
    expect(at.scope).toBe('admin');
    expect(activityQuery(at)).toBe('view=events&scope=admin&actor=usr_1');
    expect(activityLocation(new URLSearchParams('scope=audit')).scope).toBe('platform');
  });

  it("opens an old Event store link's item as the event", () => {
    expect(activityLocation(new URLSearchParams('view=types&item=e9')).event).toBe('e9');
  });

  it('writes only what differs from the defaults, and round-trips', () => {
    expect(activityQuery(activityLocation(new URLSearchParams()))).toBe('');
    const location = {
      view: 'events' as const,
      scope: 'platform' as const,
      facets: { ...withFacet(noFacets(), 'type', [KV]), workspace: { any: [], none: ['w1', 'w2'] } },
      q: 'x',
      event: 'e1',
      window: '1' as const,
      offset: 1,
    };
    const query = activityQuery(location);
    expect(query).toBe(`view=events&type=${encodeURIComponent(KV)}&not_workspace=w1&not_workspace=w2&q=x&window=1&offset=1&event=e1`);
    expect(activityLocation(new URLSearchParams(query))).toEqual(location);
  });
});

describe('the frame', () => {
  const now = Date.parse('2026-12-08T12:00:00Z');

  it('ends now, or whole windows back', () => {
    expect(frameBounds('6', 0, now)).toEqual({ since: '2026-12-08T06:00:00.000Z', until: '2026-12-08T12:00:00.000Z' });
    expect(frameBounds('6', 1, now)).toEqual({ since: '2026-12-08T00:00:00.000Z', until: '2026-12-08T06:00:00.000Z' });
  });

  it('names its period', () => {
    const english = (m: ReturnType<typeof framePeriod>) => t(m.key as never, m.values as never);
    expect(english(framePeriod('24', 0))).toBe('in the last 24 h');
    expect(english(framePeriod('24', 2))).toBe('in this 24 h frame');
  });
});

describe('types and events', () => {
  it('names a type, its service and its errors as the API does', () => {
    expect(typeLabel(KV)).toBe('KeyValueSet');
    expect(typeService(BUS_ERROR)).toBe('bus');
    expect(typeService('http://ontology.naas.ai/abi/LogProcess')).toBe('platform');
    expect(typeService('http://ontology.naas.ai/abi/ActionPerformed')).toBe('iam');
    expect(typeService('http://ontology.naas.ai/abi/ActionDenied')).toBe('iam');
    expect(isErrorType('http://ontology.naas.ai/abi/ActionDenied')).toBe(false);
    expect(isErrorType(BUS_ERROR)).toBe(true);
    expect(isErrorType(KV)).toBe(false);
    expect(t('activity.typesBadge', { count: 1 })).toBe('1 event type');
    expect(t('activity.typesBadge', { count: 1200 })).toBe('1,200 event types');
  });

  it("heads IAM's action records with their action, outcome and policy (#1865)", () => {
    const denied = event({
      action_name: 'nexus:PutFile',
      outcome: 'denied',
      decision_reason: 'explicit_deny',
      policy_id: 'pol_1',
      statement_sid: 'NoWrites',
    });
    denied._class_uri = 'http://ontology.naas.ai/abi/ActionDenied';
    expect(isDenialType(denied._class_uri)).toBe(true);
    expect(isErrorType(denied._class_uri)).toBe(false);
    expect(actionFacts(denied)).toEqual({
      action: 'nexus:PutFile',
      outcome: 'denied',
      reason: 'explicit_deny',
      policy: 'pol_1',
      statement: 'NoWrites',
    });
    const hidden = event({ action_name: 'nexus:GetFile', outcome: 'not_found', decision_reason: 'implicit_deny', statement_index: 0 });
    hidden._class_uri = 'http://ontology.naas.ai/abi/ActionDenied';
    expect(actionFacts(hidden)).toMatchObject({ policy: null, statement: '#0' });
    expect(actionFacts(event({ action_name: 'nexus:PutFile' }))).toBeNull();
  });

  it("finds an event's actor and trace, and lists its own fields only", () => {
    const e = event({ user_id: 'usr_2', actor_user_id: 'usr_1', key: 'k', attrs: { a: 1 }, created_at: '', _identity: {} });
    expect(eventActor(e)).toBe('usr_1');
    expect(eventActor(event({ user_id: 'usr_2' }))).toBe('usr_2');
    expect(eventActor(event({ actor_id: 'engine', actor_user_id: 'email-sha256:x' }))).toBe('engine');
    expect(eventActor(event({ actor_id: '', actor_user_id: 'usr_3' }))).toBe('usr_3');
    expect(eventTraceId(e)).toBeNull();
    expect(eventTraceId(event({ trace_id: 'abc' }))).toBe('abc');
    expect(eventFields(e)).toEqual([
      { key: 'actor_user_id', value: 'usr_1' },
      { key: 'attrs', value: '{"a":1}' },
      { key: 'key', value: 'k' },
      { key: 'user_id', value: 'usr_2' },
    ]);
  });
});

describe('the timeline', () => {
  const summary: EventSummary = {
    since: '2026-12-08T11:00:00+00:00',
    until: '2026-12-08T12:00:00+00:00',
    bucket_seconds: 1800,
    total: 6,
    actors: 1,
    errors: 1,
    truncated: false,
    services: [
      { service: 'keyvalue', count: 4 },
      { service: 'bus', count: 2 },
    ],
    timeline: [
      { at: '2026-12-08T11:00:00+00:00', counts: { bus: 1, keyvalue: 1 } },
      { at: '2026-12-08T11:30:00+00:00', counts: { keyvalue: 3, bus: 1 } },
    ],
    top_actors: [],
    types: [],
  };

  it('stacks each bucket by service, most events first, scaled to the tallest', () => {
    const bars = timelineBars(summary);
    expect(bars.map((b) => [b.total, b.height])).toEqual([
      [2, 50],
      [4, 100],
    ]);
    expect(bars[1].segments).toEqual([
      { service: 'keyvalue', count: 3 },
      { service: 'bus', count: 1 },
    ]);
    expect(seriesIndex(['keyvalue', 'bus'], 'bus')).toBe(1);
  });

  it('draws an empty frame flat', () => {
    expect(timelineBars({ ...summary, timeline: [{ at: summary.since, counts: {} }] })[0]).toEqual({
      at: summary.since,
      total: 0,
      height: 0,
      segments: [],
    });
  });
});

describe('the data client', () => {
  it('asks the events of a type, a search and a frame, older than a seq', () => {
    expect(eventsPath({ type: KV, q: 'usr 1', since: 'a', until: 'b', beforeSeq: 9, limit: 8 })).toBe(
      `/recent?limit=8&event_class=${encodeURIComponent(KV)}&q=usr+1&since=a&until=b&before_seq=9`,
    );
    expect(eventsPath({})).toBe('/recent?limit=100');
  });

  it("asks the Events tab's filters as the API names them", () => {
    const facets = { ...withFacet(noFacets(), 'actor', ['usr_1', 'usr_2']), service: { any: [], none: ['bus'] } };
    expect(eventsPath({ facets, q: 'x' })).toBe('/recent?limit=100&q=x&not_service=bus&actor=usr_1&actor=usr_2');
    expect(eventsPath({ facets: noFacets() })).toBe('/recent?limit=100');
  });

  it('answers the events newest first, and a refusal as a failure', async () => {
    const fetcher = vi.fn(async (url: string) =>
      url.includes('/recent')
        ? new Response(JSON.stringify([event({ _seq: 1 }), event({ _seq: 2 })]), { status: 200 })
        : new Response(JSON.stringify({ detail: 'Forbidden' }), { status: 403 }),
    );
    const api = createActivityApi('platform', fetcher);
    const events = await api.events({});
    expect(events.ok && events.data.map((e) => e._seq)).toEqual([2, 1]);
    expect(await api.types()).toEqual({ ok: false, status: 403, reason: 'Forbidden' });
    expect(fetcher).toHaveBeenLastCalledWith('/api/admin/events/types');
  });

  it("reads the administration changes' routes for the admin scope, which the server keeps to their types", async () => {
    const fetcher = vi.fn(async () => new Response(JSON.stringify([]), { status: 200 }));
    const api = createActivityApi('admin', fetcher);
    await api.events({ facets: withFacet(noFacets(), 'type', ['x']) });
    expect(fetcher).toHaveBeenLastCalledWith('/api/admin/audit/events/recent?limit=100&type=x');
    await api.types();
    expect(fetcher).toHaveBeenLastCalledWith('/api/admin/audit/events/types');
    await api.summary({ since: 'a', until: 'b' });
    expect(fetcher).toHaveBeenLastCalledWith('/api/admin/audit/events/summary?since=a&until=b');
    expect(api.live).toEqual(expect.any(Function));
  });
});
