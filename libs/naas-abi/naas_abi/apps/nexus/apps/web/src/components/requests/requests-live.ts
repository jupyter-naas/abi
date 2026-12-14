/**
 * The Requests page live (#1916): the requests recorded from now on, pushed by the API over
 * server-sent events (`GET /api/admin/requests/stream`), as Activity's events are. One tail of
 * the request log per API process feeds every open stream, while at least one is open; nothing
 * polls. Without React: the stream's query, and how the page folds what arrives into what it
 * holds (the rows, and the frame's figures).
 */
import { query } from '@/app/settings/system/data/data-api';
import { readFrames } from '@/components/activity/activity-live';
import type { Stream, StreamFrame } from '@/components/activity/activity-live-ui';
import { REQUESTS_API } from './requests-api';
import { STATUS_ORDER, statusClass } from './requests-model';
import type { RequestActor, RequestRow, RequestsSummary } from './requests-types';

export interface LiveRequestsQuery {
  actor?: string;
  q?: string;
  /** The time of the newest request held: the stream first sends the ones after it. */
  after?: string | null;
  maxSeconds?: number;
}

export type LiveRequestsStream = Stream<LiveRequestsQuery, RequestRow>;

/** The stream's query: the Requests tab's actor and search, as `/requests/recent` takes them. */
export function liveRequestsPath(q: LiveRequestsQuery): string {
  return `/stream${query({
    actor: q.actor || null,
    q: q.q || null,
    after: q.after || null,
    max_seconds: q.maxSeconds ?? 900,
  })}`;
}

/** Read the stream until it ends or `signal` aborts. */
export const streamRequests: LiveRequestsStream = (q, onFrame, signal) =>
  readFrames<StreamFrame<RequestRow>>(`${REQUESTS_API}${liveRequestsPath(q)}`, onFrame, signal);

const timeOf = (row: { at: string }): number => {
  const time = Date.parse(row.at);
  return Number.isFinite(time) ? time : Date.now();
};

/** The time of the newest request held, where a stream picks up from. */
export function newestAt(rows: RequestRow[]): string | null {
  let newest: RequestRow | null = null;
  for (const row of rows) if (!newest || timeOf(row) > timeOf(newest)) newest = row;
  return newest?.at ?? null;
}

/** The rows held (newest first) with what arrived (oldest first) on top, each request once. */
export function mergeLiveRequests(rows: RequestRow[], incoming: RequestRow[], max = 1000): RequestRow[] {
  const held = new Set(rows.map((row) => row.id));
  const fresh = incoming.filter((row) => !held.has(row.id)).reverse();
  return fresh.length ? [...fresh, ...rows].slice(0, max) : rows;
}

/**
 * The frame's figures with the requests that arrived counted in. The frame moves forward to
 * the last one: whole buckets drop off its start, empty ones join its end. The figures the
 * buckets hold (requests, errors, the status classes) are summed again from them; the actors
 * gain the newcomers; p95 keeps what the server measured (Refresh measures it again).
 */
export function addRequestsToSummary(summary: RequestsSummary, rows: RequestRow[]): RequestsSummary {
  if (rows.length === 0) return summary;
  const step = summary.bucket_seconds * 1000;
  const since = Date.parse(summary.since);
  const until = Date.parse(summary.until);
  if (!step || !Number.isFinite(since) || !Number.isFinite(until)) return summary;
  const last = Math.max(...rows.map(timeOf));
  const shift = last > until ? Math.ceil((last - until) / step) : 0;
  const start = since + shift * step;
  const timeline = summary.timeline.map((bucket, i) => ({
    at: shift ? new Date(start + i * step).toISOString() : bucket.at,
    counts: { ...(summary.timeline[i + shift]?.counts ?? {}) },
  }));
  const actors = new Map<string, RequestActor>(summary.top_actors.map((actor) => [actor.actor, { ...actor }]));
  let newcomers = 0;
  for (const row of rows) {
    const index = Math.floor((timeOf(row) - start) / step);
    const bucket = timeline[Math.min(Math.max(index, 0), timeline.length - 1)];
    if (!bucket) continue;
    const kind = statusClass(row.status);
    bucket.counts[kind] = (bucket.counts[kind] ?? 0) + 1;
    const failed = row.status !== null && row.status >= 500 ? 1 : 0;
    const actor = actors.get(row.actor);
    if (actor) {
      actor.count += 1;
      actor.errors += failed;
      if (timeOf(row) > Date.parse(actor.last_at)) actor.last_at = row.at;
    } else {
      newcomers += 1;
      actors.set(row.actor, {
        actor: row.actor,
        kind: row.actor_kind,
        ...(row.actor_name ? { name: row.actor_name } : {}),
        count: 1,
        errors: failed,
        last_at: row.at,
        p95_ms: null,
      });
    }
  }
  const classes = new Map<string, number>();
  for (const bucket of timeline) {
    for (const [kind, count] of Object.entries(bucket.counts)) classes.set(kind, (classes.get(kind) ?? 0) + count);
  }
  const total = [...classes.values()].reduce((n, c) => n + c, 0);
  const errors = classes.get('5xx') ?? 0;
  return {
    ...summary,
    since: shift ? new Date(start).toISOString() : summary.since,
    until: shift ? new Date(until + shift * step).toISOString() : summary.until,
    timeline,
    total,
    errors,
    client_errors: classes.get('4xx') ?? 0,
    error_rate: total ? errors / total : 0,
    actors: summary.actors + newcomers,
    classes: STATUS_ORDER.filter((kind) => classes.get(kind)).map((kind) => ({ status_class: kind, count: classes.get(kind) ?? 0 })),
    top_actors: [...actors.values()].sort((a, b) => b.count - a.count || a.actor.localeCompare(b.actor)).slice(0, 200),
  };
}
