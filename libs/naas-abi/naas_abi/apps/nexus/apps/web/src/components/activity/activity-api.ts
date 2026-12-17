/**
 * The Activity page's one data client: the event log's frame figures, its events, its types
 * and its live stream. A page passes it (`api`) or the page makes the one of its `scope` (the
 * routes it reads, `eventsApiOf`); tests pass a fake.
 */
import { authFetch } from '@/stores/auth';
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { query, type Failure, type Fetch, type Result } from '@/app/settings/system/data/data-api';
import { facetParams, type EventFacets } from './activity-facets';
import { streamEventsAt, type LiveStream } from './activity-live';
import { eventsApiOf, type ActivityScope, type EventSummary, type EventTypeRow } from './activity-types';
import type { AuthorizationQuery, EventAuthorization } from './event-authorization';

/** Events read per page of the Events tab. */
export const EVENTS_PAGE = 100;

export interface EventsQuery {
  /** One type IRI (the Overview's). */
  type?: string;
  /** The Events tab's filters, applied by the server. */
  facets?: EventFacets;
  q?: string;
  since?: string;
  until?: string;
  /** Only events older than this seq (the next page). */
  beforeSeq?: number | null;
  limit?: number;
}

export interface ActivityApi {
  summary(frame: { since: string; until: string; type?: string }): Promise<Result<EventSummary>>;
  /** Newest first. */
  events(q: EventsQuery): Promise<Result<PlatformEvent[]>>;
  types(): Promise<Result<EventTypeRow[]>>;
  /** The events stored from now on (server-sent events); the page's default when left out. */
  live?: LiveStream;
  /** What authorized an event: IAM's records of its trace (#1869). Without it, the inspector
   *  says nothing of it. */
  authorization?(q: AuthorizationQuery): Promise<Result<EventAuthorization>>;
}

/** One GET of the API: its JSON, or why it failed (the `detail` it gave). */
export async function call<T>(fetcher: Fetch, path: string): Promise<Result<T>> {
  let res: Response;
  try {
    res = await fetcher(path);
  } catch (error) {
    return { ok: false, status: 0, reason: error instanceof Error ? error.message : String(error) };
  }
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (res.ok) return { ok: true, data: body as T };
  const detail = (body as { detail?: unknown } | null)?.detail;
  const failure: Failure = { ok: false, status: res.status, reason: res.statusText || `HTTP ${res.status}` };
  if (typeof detail === 'string') failure.reason = detail;
  return failure;
}

/** The query of an events read: the API's parameter names, empty ones left out. */
export function eventsPath(q: EventsQuery): string {
  const base = query({
    limit: q.limit ?? EVENTS_PAGE,
    event_class: q.type || null,
    q: q.q || null,
    since: q.since ?? null,
    until: q.until ?? null,
    before_seq: q.beforeSeq ?? null,
  });
  const facets = q.facets ? new URLSearchParams(facetParams(q.facets)).toString() : '';
  return `/recent${base}${facets ? `${base ? '&' : '?'}${facets}` : ''}`;
}

export function createActivityApi(scope: ActivityScope = 'platform', fetcher: Fetch = authFetch): ActivityApi {
  const base = eventsApiOf(scope);
  return {
    summary: ({ since, until, type }) => call(fetcher, `${base}/summary${query({ since, until, event_class: type || null })}`),
    events: async (q) => {
      const read = await call<PlatformEvent[]>(fetcher, `${base}${eventsPath(q)}`);
      // The API answers oldest first.
      return read.ok ? { ok: true, data: Array.isArray(read.data) ? [...read.data].reverse() : [] } : read;
    },
    types: () => call(fetcher, `${base}/types`),
    live: streamEventsAt(base),
    authorization: (q) =>
      call(
        fetcher,
        `${base}/authorization${query({ trace_id: q.trace_id, span_id: q.span_id ?? null, event_type: q.event_type ?? null, at: q.at ?? null })}`,
      ),
  };
}
