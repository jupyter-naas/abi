/**
 * The Activity page live: the events stored from now on, pushed by the API over server-sent
 * events (`GET /api/admin/events/stream`, the administration changes' `/api/admin/audit/events/stream`). One store tail per API process feeds every open
 * stream, while at least one is open; nothing polls. Without React: the stream's frames, its
 * query, and how the page folds what arrives into what it holds.
 */
import { getApiUrl } from '@/lib/config';
import { withAuth } from '@/stores/auth';
import { msg, UserError } from '@/i18n/message';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { parseSseFrames } from '@/app/settings/system/system-traffic-model';
import { facetParams, type EventFacets } from './activity-facets';
import { eventActor, isErrorType, typeService } from './activity-model';
import { EVENTS_API, type EventSummary } from './activity-types';

export type LiveFrame =
  | { type: 'status'; state: 'live'; seq: number }
  | { type: 'status'; state: 'ended' | 'unavailable'; reason?: string }
  | { type: 'events'; events: PlatformEvent[]; dropped: number; gap?: boolean };

export interface LiveQuery {
  facets?: EventFacets;
  q?: string;
  /** The newest event held: the stream first sends the ones after it. */
  afterSeq?: number | null;
  maxSeconds?: number;
}

/** Opens one stream; resolves when it ends, rejects when it cannot be read. */
export type LiveStream = (
  query: LiveQuery,
  onFrame: (frame: LiveFrame) => void,
  signal: AbortSignal,
) => Promise<void>;

/** The stream's query: the Events tab's filters and search, as `/events/recent` takes them. */
export function livePath(query: LiveQuery): string {
  const params = new URLSearchParams();
  if (query.afterSeq !== null && query.afterSeq !== undefined) params.set('after_seq', String(query.afterSeq));
  if (query.q) params.set('q', query.q);
  for (const [key, value] of query.facets ? facetParams(query.facets) : []) params.append(key, value);
  params.set('max_seconds', String(query.maxSeconds ?? 900));
  return `/stream?${params.toString()}`;
}

/** Read the server-sent events of `path` (under the API) until they end or `signal` aborts.
 *  Raw fetch, as Live traffic's: authFetch would keep the network indicator busy for the whole
 *  stream. Shared by the Activity and Requests pages. */
export async function readFrames<F>(path: string, onFrame: (frame: F) => void, signal: AbortSignal): Promise<void> {
  const res = await fetch(`${getApiUrl()}${path}`, await withAuth({ headers: { Accept: 'text/event-stream' }, signal }));
  if (!res.ok || !res.body) {
    // A refusal the person reads; any other failure is the HTTP status (technical).
    if (res.status === 403) throw new UserError(msg('activity.live.adminRequired'));
    throw new Error(`HTTP ${res.status}`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const { frames, rest } = parseSseFrames(buffer);
    buffer = rest;
    for (const frame of frames) onFrame(frame as F);
  }
}

/** The stream of the routes at `base` (a scope's, `eventsApiOf`). */
export function streamEventsAt(base: string): LiveStream {
  return (query, onFrame, signal) => readFrames<LiveFrame>(`${base}${livePath(query)}`, onFrame, signal);
}

/** Read the platform's stream until it ends or `signal` aborts. */
export const streamEvents: LiveStream = streamEventsAt(EVENTS_API);

/** The highest seq held, where a stream picks up from. */
export function newestSeq(rows: PlatformEvent[]): number | null {
  let max: number | null = null;
  for (const row of rows) {
    if (typeof row._seq === 'number' && (max === null || row._seq > max)) max = row._seq;
  }
  return max;
}

/** The rows held (newest first) with what arrived (oldest first) on top, each event once. */
export function mergeLive(rows: PlatformEvent[], incoming: PlatformEvent[], max = 1000): PlatformEvent[] {
  const held = new Set(rows.map((row) => row._uri));
  const fresh = incoming.filter((event) => !held.has(event._uri)).reverse();
  return fresh.length ? [...fresh, ...rows].slice(0, max) : rows;
}

const at = (event: PlatformEvent): number => {
  const text = typeof event.created_at === 'string' ? event.created_at : event._stored_at;
  const time = text ? Date.parse(text) : Number.NaN;
  return Number.isFinite(time) ? time : Date.now();
};

/** The figures by service, as the frame's buckets sum them. */
function withTotals(summary: EventSummary): EventSummary {
  const services = new Map<string, number>();
  for (const bucket of summary.timeline) {
    for (const [service, count] of Object.entries(bucket.counts)) services.set(service, (services.get(service) ?? 0) + count);
  }
  return {
    ...summary,
    total: [...services.values()].reduce((n, c) => n + c, 0),
    services: [...services.entries()]
      .map(([service, count]) => ({ service, count }))
      .sort((a, b) => b.count - a.count || a.service.localeCompare(b.service)),
  };
}

/** What a frame's figures are summed from: Activity's and the Requests page's. */
interface FrameBuckets {
  since: string;
  until: string;
  bucket_seconds: number;
  timeline: { at: string; counts: Record<string, number> }[];
}

/**
 * The frame's buckets moved forward to `now`, its new end. Empty ones join its end, and one
 * drops off its start only once a whole one has passed: the frame holds its length and at most
 * a bucket more, never less, so no event of "the last 24 h" leaves its figures early (#2312).
 */
export function slideFrame<S extends FrameBuckets>(summary: S, now: number): S {
  const step = summary.bucket_seconds * 1000;
  const until = Date.parse(summary.until);
  const since = Date.parse(summary.since);
  if (!step || !Number.isFinite(until) || !Number.isFinite(since) || now <= until) return summary;
  const length = Math.floor((until - since) / step);
  const reached = Math.floor((now - since) / step) + 1;
  const dropped = Math.max(0, reached - length - 1);
  const start = since + dropped * step;
  return {
    ...summary,
    since: dropped ? new Date(start).toISOString() : summary.since,
    until: new Date(now).toISOString(),
    timeline: Array.from({ length: reached - dropped }, (_, i) => ({
      at: new Date(start + i * step).toISOString(),
      counts: { ...(summary.timeline[i + dropped]?.counts ?? {}) },
    })),
  };
}

/**
 * The frame moved forward to `now` (`slideFrame`), its figures by service following its
 * buckets. The errors and actors, which the buckets do not split, keep what they had.
 */
export function slideSummary(summary: EventSummary, now: number): EventSummary {
  const moved = slideFrame(summary, now);
  return moved === summary ? summary : withTotals(moved);
}

/** The frame's figures with the events that arrived counted in (the frame moved to the last). */
export function addToSummary(summary: EventSummary, events: PlatformEvent[]): EventSummary {
  if (events.length === 0) return summary;
  const moved = slideSummary(summary, Math.max(...events.map(at)));
  const step = moved.bucket_seconds * 1000;
  const since = Date.parse(moved.since);
  const timeline = moved.timeline.map((bucket) => ({ ...bucket, counts: { ...bucket.counts } }));
  const known = new Set((moved.facets?.actors ?? moved.top_actors).map((a) => a.actor));
  let errors = moved.errors;
  let actors = moved.actors;
  for (const event of events) {
    const index = Math.floor((at(event) - since) / step);
    const bucket = timeline[Math.min(Math.max(index, 0), timeline.length - 1)];
    if (!bucket) continue;
    const service = typeService(event._class_uri);
    bucket.counts[service] = (bucket.counts[service] ?? 0) + 1;
    if (isErrorType(event._class_uri)) errors += 1;
    const actor = eventActor(event);
    if (actor && !known.has(actor)) {
      known.add(actor);
      actors += 1;
    }
  }
  return withTotals({ ...moved, timeline, errors, actors });
}
