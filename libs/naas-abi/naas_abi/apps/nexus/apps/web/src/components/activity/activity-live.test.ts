import { describe, expect, it } from 'vitest';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { noFacets, withFacet } from './activity-facets';
import { addToSummary, livePath, mergeLive, newestSeq, slideSummary } from './activity-live';
import type { EventSummary } from './activity-types';

const KV = 'http://ontology.naas.ai/abi/keyvalue/KeyValueSet';
const BUS_ERROR = 'http://ontology.naas.ai/abi/bus/BusError';

const event = (seq: number, fields: Partial<PlatformEvent> = {}): PlatformEvent => ({
  _uri: `urn:e${seq}`,
  _class_uri: KV,
  _seq: seq,
  _stored_at: null,
  created_at: '2026-12-08T11:50:00.000Z',
  ...fields,
});

// A 2 h frame in four 30 min buckets.
const SUMMARY: EventSummary = {
  since: '2026-12-08T10:00:00.000Z',
  until: '2026-12-08T12:00:00.000Z',
  bucket_seconds: 1800,
  total: 6,
  actors: 1,
  errors: 1,
  truncated: false,
  services: [
    { service: 'keyvalue', count: 5 },
    { service: 'bus', count: 1 },
  ],
  timeline: [
    { at: '2026-12-08T10:00:00.000Z', counts: { keyvalue: 2 } },
    { at: '2026-12-08T10:30:00.000Z', counts: { bus: 1 } },
    { at: '2026-12-08T11:00:00.000Z', counts: { keyvalue: 1 } },
    { at: '2026-12-08T11:30:00.000Z', counts: { keyvalue: 2 } },
  ],
  top_actors: [{ actor: 'usr_a', count: 6, last_at: '2026-12-08T11:30:00Z' }],
  types: [],
  facets: { actors: [{ actor: 'usr_a', count: 6 }], workspaces: [] },
};

describe('the live stream', () => {
  it("asks for the events after the newest held, with the tab's filters and search", () => {
    const facets = withFacet(noFacets(), 'actor', ['usr_a']);
    expect(livePath({ facets, q: 'x', afterSeq: 41 })).toBe('/stream?after_seq=41&q=x&actor=usr_a&max_seconds=900');
    expect(livePath({ afterSeq: null })).toBe('/stream?max_seconds=900');
  });

  it('puts what arrives on top, newest first, each event once', () => {
    const held = [event(5), event(4)];
    const merged = mergeLive(held, [event(5), event(6), event(7)]);
    expect(merged.map((e) => e._seq)).toEqual([7, 6, 5, 4]);
    expect(mergeLive(held, [event(4)])).toBe(held);
    expect(mergeLive(held, [event(6), event(7)], 3).map((e) => e._seq)).toEqual([7, 6, 5]);
    expect(newestSeq(merged)).toBe(7);
    expect(newestSeq([])).toBeNull();
  });
});

describe('a live frame', () => {
  it('counts in what arrives: its bucket, its service, an error, a new actor', () => {
    const next = addToSummary(SUMMARY, [event(7, { actor_user_id: 'usr_b' }), event(8, { _class_uri: BUS_ERROR, actor_user_id: 'usr_a' })]);

    expect(next.total).toBe(8);
    expect(next.errors).toBe(2);
    expect(next.actors).toBe(2);
    expect(next.timeline.at(-1)?.counts).toEqual({ keyvalue: 3, bus: 1 });
    expect(next.services).toEqual([
      { service: 'keyvalue', count: 6 },
      { service: 'bus', count: 2 },
    ]);
    expect(next.since).toBe(SUMMARY.since);
  });

  it('moves forward with the clock or a later event, and loses no event of its length', () => {
    const moved = slideSummary(SUMMARY, Date.parse('2026-12-08T12:10:00.000Z'));
    expect([moved.since, moved.until]).toEqual([SUMMARY.since, '2026-12-08T12:10:00.000Z']);
    expect(moved.timeline).toEqual([...SUMMARY.timeline, { at: '2026-12-08T12:00:00.000Z', counts: {} }]);
    expect(moved.total).toBe(6);
    expect(slideSummary(SUMMARY, Date.parse(SUMMARY.until))).toBe(SUMMARY);

    const later = addToSummary(SUMMARY, [event(9, { created_at: '2026-12-08T12:05:00.000Z' })]);
    expect(later.until).toBe('2026-12-08T12:05:00.000Z');
    expect(later.timeline.at(-1)?.counts).toEqual({ keyvalue: 1 });
    expect(later.total).toBe(7);
  });

  it('drops a bucket off its start once a whole one has passed, one step or several', () => {
    const end = Date.parse('2026-12-08T12:35:00.000Z');
    const moved = slideSummary(SUMMARY, end);
    expect([moved.since, moved.until]).toEqual(['2026-12-08T10:30:00.000Z', '2026-12-08T12:35:00.000Z']);
    expect(moved.timeline.map((b) => [b.at.slice(11, 16), b.counts])).toEqual([
      ['10:30', { bus: 1 }],
      ['11:00', { keyvalue: 1 }],
      ['11:30', { keyvalue: 2 }],
      ['12:00', {}],
      ['12:30', {}],
    ]);
    expect(moved.total).toBe(4);
    let ticked = SUMMARY;
    for (let now = Date.parse(SUMMARY.until); now <= end; now += 30_000) ticked = slideSummary(ticked, now);
    expect(ticked).toEqual(moved);
    // Far later: a whole new frame.
    expect(slideSummary(SUMMARY, Date.parse('2026-12-09T12:00:00.000Z')).total).toBe(0);
  });
});
