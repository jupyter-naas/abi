/**
 * The Activity page's state and figures, without React: where it is (`?view=`, the filters,
 * the frame and the open event, all in the URL), the frame's bounds, and what the Overview
 * and the inspector draw from the API's answers.
 */
import type { PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { facetParams, facetsOfParams, type EventFacets } from './activity-facets';
import type { ActivityScope, EventSummary } from './activity-types';

export type ActivityView = 'overview' | 'events' | 'types';

export const ACTIVITY_TABS: { id: ActivityView; label: string; description: string }[] = [
  { id: 'overview', label: 'Overview', description: 'What happened in a frame of time: its events, actors and errors, by service' },
  {
    id: 'events',
    label: 'Events',
    description: 'The event log, newest first, as a table, a list or a graph: open an event for its fields, payload, graph and trace',
  },
  { id: 'types', label: 'Types', description: 'Every event type, with its service, how many are stored and the last one' },
];

export type FrameWindow = '1' | '6' | '12' | '24' | '48';

export const FRAME_WINDOWS: { id: FrameWindow; label: string }[] = [
  { id: '1', label: '1 h' },
  { id: '6', label: '6 h' },
  { id: '12', label: '12 h' },
  { id: '24', label: '24 h' },
  { id: '48', label: '48 h' },
];

export const DEFAULT_WINDOW: FrameWindow = '24';
const HOUR = 3_600_000;

export interface ActivityLocation {
  view: ActivityView;
  /** What part of the log the page reads: all of it, or the administration changes alone (its
   *  Administration filter, `?scope=admin`). */
  scope: ActivityScope;
  /** What the page is narrowed to: the Events tab's filters (type, service, actor, workspace);
   *  the Overview reads the first type. */
  facets: EventFacets;
  /** The Events search; ''. */
  q: string;
  /** The open event's IRI. */
  event: string | null;
  window: FrameWindow;
  /** How many windows back the Overview's frame is (0: it ends now). */
  offset: number;
  /** An old Graph tab link (`?view=graph`, #1920): Events opens on a Graph view. Never written
   *  back: the next URL the page writes says `view=events`. */
  graph?: boolean;
}

function viewOf(value: string | null): ActivityView {
  // The Graph was a tab of its own: it is a view of Events now (#1920).
  if (value === 'graph') return 'events';
  return value === 'events' || value === 'types' ? value : 'overview';
}

/** The Administration filter's value in the URL (`?scope=admin`). */
export const ADMIN_SCOPE_PARAM = 'admin';

function scopeOf(value: string | null): ActivityScope {
  return value === ADMIN_SCOPE_PARAM ? 'admin' : 'platform';
}

function windowOf(value: string | null): FrameWindow {
  return FRAME_WINDOWS.some((w) => w.id === value) ? (value as FrameWindow) : DEFAULT_WINDOW;
}

/** Where the page is, from its query. An old Event store link's `?item=` opens that event; an
 *  old Graph tab link (`?view=graph`) opens Events on a Graph view. */
export function activityLocation(params: URLSearchParams): ActivityLocation {
  const offset = Number.parseInt(params.get('offset') ?? '', 10);
  return {
    ...(params.get('view') === 'graph' ? { graph: true } : {}),
    view: viewOf(params.get('view')),
    scope: scopeOf(params.get('scope')),
    facets: facetsOfParams(params),
    q: params.get('q') ?? '',
    event: params.get('event') || params.get('item') || null,
    window: windowOf(params.get('window')),
    offset: Number.isFinite(offset) && offset > 0 ? offset : 0,
  };
}

/** The query for `location`: only what differs from the defaults, so a plain link stays plain. */
export function activityQuery(location: ActivityLocation): string {
  const params = new URLSearchParams();
  if (location.view !== 'overview') params.set('view', location.view);
  if (location.scope === 'admin') params.set('scope', ADMIN_SCOPE_PARAM);
  for (const [key, value] of facetParams(location.facets)) params.append(key, value);
  if (location.q) params.set('q', location.q);
  if (location.window !== DEFAULT_WINDOW) params.set('window', location.window);
  if (location.offset > 0) params.set('offset', String(location.offset));
  if (location.event) params.set('event', location.event);
  return params.toString();
}

/** The one type the Overview is narrowed to; '' for every type. */
export function locationType(location: Pick<ActivityLocation, 'facets'>): string {
  return location.facets.type.any[0] ?? '';
}

/** The frame `offset` windows back from `now`, as ISO times. */
export function frameBounds(window: FrameWindow, offset: number, now: number): { since: string; until: string } {
  const span = Number(window) * HOUR;
  const until = now - offset * span;
  return { since: new Date(until - span).toISOString(), until: new Date(until).toISOString() };
}

/** How the figures name their frame: "in the last 24 h", or "in this 24 h frame" once moved back. */
export function framePeriod(window: FrameWindow, offset: number): string {
  return offset === 0 ? `in the last ${window} h` : `in this ${window} h frame`;
}

const ABI = 'http://ontology.naas.ai/abi/';

/** A type's own name: the last segment of its IRI. */
export function typeLabel(uri: string): string {
  const last = uri.replace(/\/+$/, '').split('/').pop() ?? uri;
  return last.split('#').pop() || uri;
}

/** Types without a service segment that still belong to a service: IAM's action records (#1865). */
const SERVICE_OF_TYPE: Record<string, string> = {
  [`${ABI}ActionPerformed`]: 'iam',
  [`${ABI}ActionDenied`]: 'iam',
};

/** The service a type belongs to (the API's rule): `bus` for `…/abi/bus/BusError`, `iam` for
 *  IAM's action records, else `platform`. */
export function typeService(uri: string): string {
  if (SERVICE_OF_TYPE[uri]) return SERVICE_OF_TYPE[uri];
  if (!uri.startsWith(ABI)) return 'platform';
  const segments = uri.slice(ABI.length).split('/');
  return segments.length > 1 && segments[0] ? segments[0] : 'platform';
}

export function isErrorType(uri: string): boolean {
  return typeLabel(uri).endsWith('Error');
}

/** IAM's record of a call it refused (#1865): not an error of a service, but shown as one. */
export function isDenialType(uri: string): boolean {
  return uri === `${ABI}ActionDenied`;
}

/** What IAM's action records say (#1865), as the inspector heads them. */
export interface ActionFacts {
  /** The qualified action, `nexus:PutFile`. */
  action: string;
  /** `performed`, `denied`, or `not_found` (refused and hidden). */
  outcome: string | null;
  /** IAM's reason: `allow`, `explicit_deny`, `implicit_deny`, `container_mismatch`… */
  reason: string | null;
  /** The policy whose statement decided, and that statement (its sid, else its index). */
  policy: string | null;
  statement: string | null;
}

/** The facts of an `ActionPerformed` or `ActionDenied`; null for any other event. */
export function actionFacts(event: PlatformEvent): ActionFacts | null {
  const action = text(event.action_name);
  if (!action || !(isDenialType(event._class_uri) || event._class_uri === `${ABI}ActionPerformed`)) return null;
  const index = text(event.statement_index);
  return {
    action,
    outcome: text(event.outcome),
    reason: text(event.decision_reason),
    policy: text(event.policy_id),
    statement: text(event.statement_sid) ?? (index === null ? null : `#${index}`),
  };
}

function text(value: unknown): string | null {
  if (typeof value === 'string') return value.trim() || null;
  if (typeof value === 'number' && Number.isFinite(value)) return String(value);
  return null;
}

/**
 * Who an event happened for, as the activity log names actors (#1864): the call's IAM
 * principal id (`actor_id`: the user, else the service account), else on older events the
 * user (`actor_user_id`, then `user_id`). The server reads it in the same order.
 */
export function eventActor(event: PlatformEvent): string | null {
  return text(event.actor_id) ?? text(event.actor_user_id) ?? text(event.user_id);
}

/** The trace an event was recorded in (#1864 puts it on events); null on older ones. */
export function eventTraceId(event: PlatformEvent): string | null {
  return text(event.trace_id) ?? text(event.traceId);
}

/** When it happened. */
export function eventTime(event: PlatformEvent): string | null {
  return text(event.created_at) ?? text(event._stored_at);
}

export interface EventField {
  key: string;
  value: string;
}

/** The event's own fields, as the inspector lists them: its properties, not the store's
 *  (`_…`) nor the property IRIs; objects and lists as JSON. */
export function eventFields(event: PlatformEvent): EventField[] {
  const fields: EventField[] = [];
  for (const [key, value] of Object.entries(event)) {
    if (key.startsWith('_') || value === null || value === undefined || value === '') continue;
    fields.push({ key, value: typeof value === 'object' ? JSON.stringify(value) : String(value) });
  }
  return fields.sort((a, b) => a.key.localeCompare(b.key));
}

export interface TimelineSegment {
  service: string;
  count: number;
}

export interface TimelineBar {
  at: string;
  total: number;
  /** Its height, as a share of the tallest bar (0–100). */
  height: number;
  segments: TimelineSegment[];
}

/** What a timeline draws: its series (most first) and its buckets. The event log's summary, or
 *  another page's figures in the same shape (Requests: one series per status class). */
export type TimelineSource = Pick<EventSummary, 'since' | 'until' | 'services' | 'timeline'>;

/** The services of a frame, most events first: the timeline stacks and colours them in this order. */
export function timelineServices(summary: TimelineSource): string[] {
  return summary.services.map((s) => s.service);
}

/** The timeline's bars: each bucket's events, stacked by service, scaled to the tallest. */
export function timelineBars(summary: TimelineSource): TimelineBar[] {
  const order = timelineServices(summary);
  const totals = summary.timeline.map((bucket) => Object.values(bucket.counts).reduce((n, c) => n + c, 0));
  const tallest = Math.max(0, ...totals);
  return summary.timeline.map((bucket, index) => ({
    at: bucket.at,
    total: totals[index],
    height: tallest ? (totals[index] / tallest) * 100 : 0,
    segments: order
      .filter((service) => (bucket.counts[service] ?? 0) > 0)
      .map((service) => ({ service, count: bucket.counts[service] })),
  }));
}

/** How many colours the timeline cycles through (`--activity-series-<n>` in activity.css). */
export const SERIES_COLOURS = 8;

export function seriesIndex(services: string[], service: string): number {
  const index = services.indexOf(service);
  return (index < 0 ? services.length : index) % SERIES_COLOURS;
}

/** "N event types", for the page's badge. */
export function typesBadge(count: number): string {
  return `${count.toLocaleString('en-US')} event ${count === 1 ? 'type' : 'types'}`;
}
