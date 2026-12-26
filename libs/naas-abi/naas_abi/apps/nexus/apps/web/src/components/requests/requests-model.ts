/**
 * The Requests page's state and figures, without React: where it is (`?view=`, the frame, the
 * actor and search, the open request, all in the URL) and what the Overview, the table and the
 * inspector draw from the API's answers. The frame is the Activity page's (1–48 h, ‹ Now ›).
 */
import type { Formatter } from '@/i18n/format';
import { DEFAULT_WINDOW, FRAME_WINDOWS, type FrameWindow } from '@/components/activity/activity-model';
import type { RequestRow, RequestsSummary } from './requests-types';

export type RequestsView = 'overview' | 'requests' | 'actors';

/** The tabs, in order; their names and descriptions are `requests.tabs.<id>` in the catalog. */
export const REQUESTS_TABS: { id: RequestsView }[] = [{ id: 'overview' }, { id: 'requests' }, { id: 'actors' }];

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

/** The next shorter frame the page offers; null at the shortest. */
export function shorterWindow(window: FrameWindow): FrameWindow | null {
  const at = FRAME_WINDOWS.findIndex((w) => w.id === window);
  return FRAME_WINDOWS[at - 1]?.id ?? null;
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

/** "120 ms", "1.4 s", "12 s" in the page's language; an em dash without a duration. */
export function formatDuration(format: Formatter, ms: number | null | undefined): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return '—';
  if (ms < 1000) return format.number(Math.round(ms), { style: 'unit', unit: 'millisecond', unitDisplay: 'short' });
  const seconds = ms / 1000;
  const digits = seconds >= 10 ? 0 : 1;
  return format.number(seconds, {
    style: 'unit',
    unit: 'second',
    unitDisplay: 'short',
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

/** "0%", "0.4%", "12%" ("0,4 %" in French): one decimal under 10 %. */
export function formatRate(format: Formatter, rate: number): string {
  const share = Number.isFinite(rate) && rate > 0 ? rate : 0;
  const digits = share === 0 || share >= 0.1 ? 0 : 1;
  return format.number(share, { style: 'percent', minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** How a row names its actor: the name the identity graph gives, else the id. */
export function actorLabel(row: { actor: string; actor_name?: string | null; name?: string | null }): string {
  return row.actor_name || row.name || row.actor;
}

/** `GET /api/things`, for the inspector's title; null without either (the page says "Request"). */
export function requestTitle(row: RequestRow): string | null {
  return [row.method, row.path].filter(Boolean).join(' ') || null;
}

export type RequestTab = 'request' | 'trace';

/** Request always; Trace once the request names its trace (#1864). Named by `requests.inspector.tabs`. */
export function requestTabs(row: RequestRow): { id: RequestTab }[] {
  const tabs: { id: RequestTab }[] = [{ id: 'request' }];
  if (row.trace_id) tabs.push({ id: 'trace' });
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

