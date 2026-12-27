import { describe, expect, it } from 'vitest';
import { addRequestsToSummary, liveRequestsPath, mergeLiveRequests, newestAt } from './requests-live';
import type { RequestRow, RequestsSummary } from './requests-types';

const row = (actor: string, seq: number, at: string, status = 200): RequestRow => ({
  id: `${actor}/${seq}`,
  actor,
  actor_kind: 'user',
  seq,
  at,
  method: 'GET',
  path: '/api/things',
  status,
  duration_ms: 5,
  correlation_id: null,
  trace_id: null,
  attributes: {},
});

const SUMMARY: RequestsSummary = {
  since: '2026-12-08T10:00:00.000Z',
  until: '2026-12-08T12:00:00.000Z',
  bucket_seconds: 3600,
  total: 3,
  errors: 1,
  client_errors: 0,
  error_rate: 1 / 3,
  p95_ms: 40,
  actors: 1,
  truncated: false,
  classes: [
    { status_class: '2xx', count: 2 },
    { status_class: '5xx', count: 1 },
  ],
  timeline: [
    { at: '2026-12-08T10:00:00.000Z', counts: { '2xx': 2 } },
    { at: '2026-12-08T11:00:00.000Z', counts: { '5xx': 1 } },
  ],
  top_actors: [{ actor: 'usr_a', kind: 'user', count: 3, errors: 1, last_at: '2026-12-08T11:10:00.000Z', p95_ms: 40 }],
};

describe('Requests live', () => {
  it("asks the stream for the tab's actor and search, from the newest request held", () => {
    expect(liveRequestsPath({ actor: 'usr_a', q: 'files', after: '2026-12-08T11:00:00Z' })).toBe(
      '/stream?actor=usr_a&q=files&after=2026-12-08T11%3A00%3A00Z&max_seconds=900',
    );
    expect(liveRequestsPath({})).toBe('/stream?max_seconds=900');
  });

  it('picks up from the newest request held, and puts what arrives on top, each once', () => {
    const held = [row('usr_a', 2, '2026-12-08T11:02:00Z'), row('usr_a', 1, '2026-12-08T11:01:00Z')];
    expect(newestAt(held)).toBe('2026-12-08T11:02:00Z');
    expect(newestAt([])).toBeNull();
    const incoming = [row('usr_a', 2, '2026-12-08T11:02:00Z'), row('svc', 1, '2026-12-08T11:03:00Z'), row('svc', 2, '2026-12-08T11:04:00Z')];
    expect(mergeLiveRequests(held, incoming).map((r) => r.id)).toEqual(['svc/2', 'svc/1', 'usr_a/2', 'usr_a/1']);
    expect(mergeLiveRequests(held, incoming, 3)).toHaveLength(3);
    expect(mergeLiveRequests(held, [held[0]])).toBe(held);
  });

  it('counts what arrives into its bucket, its status class and its actor', () => {
    const next = addRequestsToSummary(SUMMARY, [row('usr_a', 4, '2026-12-08T11:30:00Z', 404), row('svc', 1, '2026-12-08T11:31:00Z', 503)]);
    expect(next.timeline[1].counts).toEqual({ '5xx': 2, '4xx': 1 });
    expect([next.total, next.errors, next.client_errors, next.actors]).toEqual([5, 2, 1, 2]);
    expect(next.error_rate).toBeCloseTo(0.4);
    expect(next.classes).toEqual([
      { status_class: '2xx', count: 2 },
      { status_class: '4xx', count: 1 },
      { status_class: '5xx', count: 2 },
    ]);
    expect(next.top_actors.map((a) => [a.actor, a.count, a.errors])).toEqual([
      ['usr_a', 4, 1],
      ['svc', 1, 1],
    ]);
    expect(next.p95_ms).toBe(40);
    expect(next.since).toBe(SUMMARY.since);
  });

  it('moves the frame forward to the last request, and loses no request of its length', () => {
    const next = addRequestsToSummary(SUMMARY, [row('usr_a', 4, '2026-12-08T12:20:00Z')]);
    expect([next.since, next.until]).toEqual([SUMMARY.since, '2026-12-08T12:20:00.000Z']);
    expect(next.timeline.map((b) => b.counts)).toEqual([{ '2xx': 2 }, { '5xx': 1 }, { '2xx': 1 }]);
    expect([next.total, next.errors]).toEqual([4, 1]);

    // A whole bucket has passed: the first one is out of the frame.
    const later = addRequestsToSummary(next, [row('usr_a', 5, '2026-12-08T13:10:00Z')]);
    expect([later.since, later.until]).toEqual(['2026-12-08T11:00:00.000Z', '2026-12-08T13:10:00.000Z']);
    expect(later.timeline.map((b) => b.counts)).toEqual([{ '5xx': 1 }, { '2xx': 1 }, { '2xx': 1 }]);
    expect([later.total, later.errors]).toEqual([3, 1]);
    expect(addRequestsToSummary(SUMMARY, [])).toBe(SUMMARY);
  });
});
