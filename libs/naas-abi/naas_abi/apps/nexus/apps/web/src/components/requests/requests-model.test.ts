import { describe, expect, it } from 'vitest';
import {
  actorLabel,
  formatDuration,
  formatRate,
  requestActor,
  requestFields,
  requestTabs,
  requestsLocation,
  requestsQuery,
  requestsTimeline,
} from './requests-model';
import type { RequestRow, RequestsSummary } from './requests-types';

const row = (fields: Partial<RequestRow> = {}): RequestRow => ({
  id: 'usr_a/7',
  actor: 'usr_a',
  actor_kind: 'user',
  seq: 7,
  at: '2026-12-08T11:30:00+00:00',
  method: 'GET',
  path: '/api/things',
  status: 200,
  duration_ms: 12,
  correlation_id: 'req-1',
  trace_id: null,
  attributes: { method: 'GET', path: '/api/things', query_params: { a: '1' }, ip: '' },
  ...fields,
});

describe('Requests location', () => {
  it('reads the view, frame, actor, search and open request, and writes back only what differs', () => {
    const location = requestsLocation(
      new URLSearchParams('view=requests&actor=usr_a&q=files&window=6&offset=2&request=usr_a%2F7'),
    );
    expect(location).toEqual({ view: 'requests', actor: 'usr_a', q: 'files', request: 'usr_a/7', window: '6', offset: 2 });
    expect(requestsQuery(location)).toBe('view=requests&actor=usr_a&q=files&window=6&offset=2&request=usr_a%2F7');
    expect(requestsQuery(requestsLocation(new URLSearchParams('view=nope&window=9&offset=-1')))).toBe('');
  });

  it("finds a request's actor even when the actor's name holds a slash", () => {
    expect(requestActor('svc/worker/12')).toBe('svc/worker');
    expect(requestActor('usr_a/7')).toBe('usr_a');
  });
});

describe('Requests figures', () => {
  it('writes durations and rates the way the page reads them', () => {
    expect([formatDuration(42.4), formatDuration(1400), formatDuration(12_400), formatDuration(null)]).toEqual([
      '42 ms',
      '1.4 s',
      '12 s',
      '—',
    ]);
    expect([formatRate(0), formatRate(0.004), formatRate(0.123)]).toEqual(['0 %', '0.4 %', '12 %']);
  });

  it('names an actor by its name when known, else by its id', () => {
    expect(actorLabel(row({ actor_name: 'Ada' }))).toBe('Ada');
    expect(actorLabel(row())).toBe('usr_a');
  });

  it('lists what a request recorded, then its ids; Trace shows once it names its trace', () => {
    expect(requestFields(row()).map((f) => f.key)).toEqual(['method', 'path', 'query_params', 'request id']);
    expect(requestFields(row()).find((f) => f.key === 'query_params')?.value).toBe('{"a":"1"}');
    expect(requestTabs(row()).map((t) => t.id)).toEqual(['request']);
    expect(requestTabs(row({ trace_id: 'abc' })).map((t) => t.id)).toEqual(['request', 'trace']);
  });

  it('draws the frame as a timeline of status classes, successes first', () => {
    const summary = {
      since: 's',
      until: 'u',
      classes: [
        { status_class: '5xx', count: 1 },
        { status_class: '2xx', count: 9 },
      ],
      timeline: [{ at: 's', counts: { '2xx': 9, '5xx': 1 } }],
    } as RequestsSummary;
    expect(requestsTimeline(summary).services).toEqual([
      { service: '2xx', count: 9 },
      { service: '5xx', count: 1 },
    ]);
  });
});
