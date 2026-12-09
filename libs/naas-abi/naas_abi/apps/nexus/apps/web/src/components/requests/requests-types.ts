/** What the request log's API answers (`/api/admin/requests/*`, Nexus `admin.py`, #1873). */

/** One HTTP request the API served, as the activity log recorded it. */
export interface RequestRow {
  /** `<actor>/<seq>`. */
  id: string;
  actor: string;
  /** `user`, `service`, `anonymous`, or the prefix of a namespaced actor. */
  actor_kind: string;
  /** The actor's name, when the identity graph knows it. */
  actor_name?: string | null;
  seq: number | null;
  at: string;
  method: string | null;
  path: string | null;
  status: number | null;
  duration_ms: number | null;
  /** The request's `x-request-id`. */
  correlation_id: string | null;
  /** The trace it ran in (#1864): the key its spans and its events share; null on requests recorded before. */
  trace_id: string | null;
  /** Everything recorded with it, credentials left out. */
  attributes: Record<string, unknown>;
}

export interface RequestsPage {
  requests: RequestRow[];
  /** The cursor of the older page; null on the last. */
  next: string | null;
}

export interface RequestActor {
  actor: string;
  kind: string;
  name?: string;
  count: number;
  errors: number;
  last_at: string;
  p95_ms: number | null;
}

/** A frame's figures (`GET /requests/summary`). */
export interface RequestsSummary {
  since: string;
  until: string;
  bucket_seconds: number;
  total: number;
  /** Responses of 500 or more. */
  errors: number;
  /** Responses from 400 to 499. */
  client_errors: number;
  /** `errors / total`, 0 with none. */
  error_rate: number;
  p95_ms: number | null;
  actors: number;
  /** More requests than one summary reads: the figures are of the first ones. */
  truncated: boolean;
  classes: { status_class: string; count: number }[];
  /** One bucket per `bucket_seconds` from `since`: its requests per status class. */
  timeline: { at: string; counts: Record<string, number> }[];
  /** The actors of the frame, most requests first (at most 200). */
  top_actors: RequestActor[];
}

/** Where the page reads: the platform's whole log. A workspace's (#1877, later) would narrow it. */
export type RequestsScope = 'platform';
