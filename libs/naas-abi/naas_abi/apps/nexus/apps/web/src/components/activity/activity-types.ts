/** What the event log's API answers (`/api/admin/events/*`, Nexus `admin.py`). */

/** A frame's figures (`GET /events/summary`). */
export interface EventSummary {
  since: string;
  until: string;
  bucket_seconds: number;
  total: number;
  actors: number;
  errors: number;
  /** More events than the API sums in one frame: the figures are of the first ones. */
  truncated: boolean;
  services: { service: string; count: number }[];
  /** One bucket per `bucket_seconds` from `since`: its events per service. */
  timeline: { at: string; counts: Record<string, number> }[];
  top_actors: { actor: string; count: number; last_at: string; name?: string }[];
  types: { event_type: string; label: string; service: string; count: number; last_at: string }[];
  /** Every actor and workspace of the frame (the most active first, at most 200 each): the
   *  choices of the Events tab's filters. */
  facets?: {
    actors: { actor: string; count: number; name?: string }[];
    workspaces: { workspace: string; count: number; name?: string }[];
  };
}

/** An event type (`GET /events/types`): registered, stored, or both. */
export interface EventTypeRow {
  uri: string;
  label: string;
  service: string;
  /** How many are stored. */
  count: number;
  /** When the last one was; null with none stored. */
  last_at: string | null;
  /** Its class is loaded (it can be read back as an event). */
  registered: boolean;
}

/** Where the page reads: the platform's whole log. A workspace's (#1877, later) would narrow it. */
export type ActivityScope = 'platform';
