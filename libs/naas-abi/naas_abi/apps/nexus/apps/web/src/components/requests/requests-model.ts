/**
 * The Requests page's state and figures, without React: where it is (`?view=`, the frame, the
 * actor and search, the open request, all in the URL) and what the Overview, the table and the
 * inspector draw from the API's answers. The frame is the Activity page's (1–48 h, ‹ Now ›).
 */
import { DEFAULT_WINDOW, FRAME_WINDOWS, type FrameWindow } from '@/components/activity/activity-model';
import type { RequestRow, RequestsSummary } from './requests-types';

export type RequestsView = 'overview' | 'requests' | 'actors';

export const REQUESTS_TABS: { id: RequestsView; label: string; description: string }[] = [
  { id: 'overview', label: 'Overview', description: 'The API calls of a frame of time: how many, how many failed, how fast, and by whom' },
  { id: 'requests', label: 'Requests', description: 'Every API call, newest first: open one for what was asked and answered' },
  { id: 'actors', label: 'Actors', description: 'Who called the API in the frame: users, services and anonymous calls' },
];

export interface RequestsLocation {
  view: RequestsView;
  /** The actor the page is narrowed to; ''. */
  actor: string;
  /** The Requests search; ''. */
  q: string;
  /** The open request's id (`<actor>/<seq>`). */
  request: string | null;
  window: FrameWindow;
  /** How many windows back the frame is (0: it ends now). */
  offset: number;
}

function viewOf(value: string | null): RequestsView {
  return value === 'requests' || value === 'actors' ? value : 'overview';
}

function windowOf(value: string | null): FrameWindow {
  return FRAME_WINDOWS.some((w) => w.id === value) ? (value as FrameWindow) : DEFAULT_WINDOW;
}

/** Where the page is, from its query. */
export function requestsLocation(params: URLSearchParams): RequestsLocation {
  const offset = Number.parseInt(params.get('offset') ?? '', 10);
  return {
    view: viewOf(params.get('view')),
    actor: params.get('actor') ?? '',
    q: params.get('q') ?? '',
    request: params.get('request') || null,
    window: windowOf(params.get('window')),
    offset: Number.isFinite(offset) && offset > 0 ? offset : 0,
  };
}

/** The query for `location`: only what differs from the defaults, so a plain link stays plain. */
export function requestsQuery(location: RequestsLocation): string {
  const params = new URLSearchParams();
  if (location.view !== 'overview') params.set('view', location.view);
  if (location.actor) params.set('actor', location.actor);
  if (location.q) params.set('q', location.q);
  if (location.window !== DEFAULT_WINDOW) params.set('window', location.window);
  if (location.offset > 0) params.set('offset', String(location.offset));
  if (location.request) params.set('request', location.request);
  return params.toString();
}

/** The actor of a request id (`<actor>/<seq>`): an actor's name may hold `/`, its seq never. */
export function requestActor(id: string): string {
  const cut = id.lastIndexOf('/');
  return cut > 0 ? id.slice(0, cut) : id;
}

/** "120 ms", "1.4 s", "12 s"; an em dash without a duration. */
export function formatDuration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return '—';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  const seconds = ms / 1000;
  return `${seconds >= 10 ? Math.round(seconds) : seconds.toFixed(1)} s`;
}

/** "0 %", "0.4 %", "12 %". */
export function formatRate(rate: number): string {
  if (!Number.isFinite(rate) || rate <= 0) return '0 %';
  const percent = rate * 100;
  return `${percent >= 10 ? Math.round(percent) : percent.toFixed(1)} %`;
}

/** How a row names its actor: the name the identity graph gives, else the id. */
export function actorLabel(row: { actor: string; actor_name?: string | null; name?: string | null }): string {
  return row.actor_name || row.name || row.actor;
}

/** `GET /api/things` with its status class, for the inspector's title. */
export function requestTitle(row: RequestRow): string {
  return [row.method, row.path].filter(Boolean).join(' ') || 'Request';
}

export type RequestTab = 'request' | 'trace';

/** Request always; Trace once the request names its trace (#1864). */
export function requestTabs(row: RequestRow): { id: RequestTab; label: string }[] {
  const tabs: { id: RequestTab; label: string }[] = [{ id: 'request', label: 'Request' }];
  if (row.trace_id) tabs.push({ id: 'trace', label: 'Trace' });
  return tabs;
}

export interface RequestField {
  key: string;
  value: string;
}

/** What was recorded with a request, as the inspector lists it: its attributes, objects and
 *  lists as JSON, then its ids. */
export function requestFields(row: RequestRow): RequestField[] {
  const fields: RequestField[] = [];
  for (const [key, value] of Object.entries(row.attributes ?? {})) {
    if (value === null || value === undefined || value === '') continue;
    fields.push({ key, value: typeof value === 'object' ? JSON.stringify(value) : String(value) });
  }
  fields.sort((a, b) => a.key.localeCompare(b.key));
  if (row.correlation_id) fields.push({ key: 'request id', value: row.correlation_id });
  if (row.trace_id) fields.push({ key: 'trace id', value: row.trace_id });
  return fields;
}

/** The status classes in the order the timeline stacks them. */
export const STATUS_ORDER = ['2xx', '3xx', '4xx', '5xx', 'other'];

/** A response's status class, as the API counts them (`status_class`): 2xx to 5xx, else other. */
export function statusClass(status: number | null): string {
  return status === null || status < 200 || status >= 600 ? 'other' : `${Math.floor(status / 100)}xx`;
}

/** The frame as the Activity timeline draws it: one series per status class. */
export function requestsTimeline(summary: RequestsSummary): {
  since: string;
  until: string;
  services: { service: string; count: number }[];
  timeline: { at: string; counts: Record<string, number> }[];
} {
  const services = [...summary.classes]
    .sort((a, b) => STATUS_ORDER.indexOf(a.status_class) - STATUS_ORDER.indexOf(b.status_class))
    .map((c) => ({ service: c.status_class, count: c.count }));
  return { since: summary.since, until: summary.until, services, timeline: summary.timeline };
}

/** "N requests", for the page's badge. */
export function requestsBadge(count: number): string {
  return `${count.toLocaleString('en-US')} ${count === 1 ? 'request' : 'requests'}`;
}
