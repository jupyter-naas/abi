/**
 * The pages of the System app: the System group of the Platform Settings sidebar at
 * `/settings/system[/<view>]`, and the Activity page at `/settings/activity` (#1871: one page
 * over the event log, Overview · Events · Graph · Types in `?view=`).
 * Traces (how it ran) is a System page, with a Search and a Live mode (`?view=`); Live
 * replaces the Live traffic page (#1872). In the sidebar it sits with Activity and Requests in
 * the Observability group (#1916), its URL unchanged.
 * No React here: src/middleware.ts imports it.
 */
import { PLATFORM_ACCESS_PATH } from '@/components/access/access-paths';
import { safeDecode } from '../lib/page-helpers';
import { SECTION_PATHS, servicePagePath } from '../lib/service-pages';

export type SystemView =
  | 'overview'
  | 'services'
  | 'orchestrations'
  | 'agents'
  | 'modules'
  | 'nats'
  | 'traces'
  | 'events'
  | 'requests';

export const SYSTEM_PATH = SECTION_PATHS.system;
export const ACTIVITY_PATH = SECTION_PATHS.activity;

/** The map of the ABI code, one page per view (Settings › Platform › System). */
export const INFRASTRUCTURE_LAYERS_PATH = `${SYSTEM_PATH}/layers`;
export const INFRASTRUCTURE_DIAGRAMS_PATH = `${SYSTEM_PATH}/diagrams`;

export const SYSTEM_VIEWS: { id: SystemView; label: string; description: string }[] = [
  { id: 'overview', label: 'Overview', description: 'Health of the kernel services, modules and the NATS network' },
  { id: 'services', label: 'Services', description: 'Kernel services and their adapters' },
  { id: 'modules', label: 'Modules', description: 'Engine and remote modules, their leases and readiness' },
  { id: 'agents', label: 'Agents', description: 'Agents of the engine and of remote modules' },
  { id: 'orchestrations', label: 'Orchestrations', description: 'Jobs and workflows of the modules: their schedules, runs and failures' },
  { id: 'nats', label: 'NATS', description: 'The broker, its connections and JetStream' },
  { id: 'traces', label: 'Traces', description: 'Search traces and read their spans, or follow calls live' },
  { id: 'events', label: 'Activity', description: 'What happened on the platform: the event log, its figures and its types' },
  { id: 'requests', label: 'Requests', description: 'Who called the API: every request, its status and duration, by actor' },
];

/** The views served under `/settings/activity`: what happened, and who called. */
export const ACTIVITY_VIEWS: readonly SystemView[] = ['events', 'requests'];

/**
 * The Observability group of the sidebar (#1916), in its order: what happened (Activity), who
 * called (Requests), how it ran (Traces). Each keeps its URL: Traces stays under
 * `/settings/system`.
 */
export const OBSERVABILITY_VIEWS: readonly SystemView[] = ['events', 'requests', 'traces'];

/** The modes of the Traces page, in `?view=`: Search (the default, no parameter) and Live. */
export type TracesMode = 'search' | 'live';

export const TRACES_MODES: { id: TracesMode; label: string }[] = [
  { id: 'search', label: 'Search' },
  { id: 'live', label: 'Live' },
];

/** The mode a `?view=` value names; anything else is Search. */
export function tracesModeOf(value: string | null | undefined): TracesMode {
  return value === 'live' ? 'live' : 'search';
}

export function isSystemView(value: string | null | undefined): value is SystemView {
  return SYSTEM_VIEWS.some((view) => view.id === value);
}

/** Views renamed since: an old link (`/settings/system/jobs`, `?tab=jobs`) opens the new one. */
export const RENAMED_SYSTEM_VIEWS: Readonly<Record<string, SystemView>> = { jobs: 'orchestrations' };

/** The view an old or current id names, or null. */
export function systemViewOf(value: string | null | undefined): SystemView | null {
  if (!value) return null;
  if (isSystemView(value)) return value;
  return Object.hasOwn(RENAMED_SYSTEM_VIEWS, value) ? RENAMED_SYSTEM_VIEWS[value] : null;
}

/** `/settings/system` for the overview, `/settings/activity` for Activity (the event log),
 *  `/settings/system/<view>` for the others. */
export function systemViewPath(view: SystemView): string {
  if (view === 'overview') return SYSTEM_PATH;
  if (view === 'events') return ACTIVITY_PATH;
  return `${ACTIVITY_VIEWS.includes(view) ? ACTIVITY_PATH : SYSTEM_PATH}/${view}`;
}

/** A trace in the Traces page (its Search mode). */
export function systemTracePath(traceId: string): string {
  return `${systemViewPath('traces')}?trace=${encodeURIComponent(traceId)}`;
}

/** The Traces page in one mode: Search with no parameter, Live as `?view=live`. */
export function systemTracesPath(mode: TracesMode = 'search'): string {
  const path = systemViewPath('traces');
  return mode === 'live' ? `${path}?view=live` : path;
}

/**
 * Where a link to the Activity group's old Live traffic or Traces page goes: the Traces
 * page under System, its query kept (`trace`, `span`, the filters). Live traffic opens
 * Live, unless the link names a mode already.
 */
export function movedTracesPath(old: 'traffic' | 'traces', params: URLSearchParams): string {
  const rest = new URLSearchParams(params);
  if (old === 'traffic' && !rest.has('view')) rest.set('view', 'live');
  const query = rest.toString();
  return query ? `${systemViewPath('traces')}?${query}` : systemViewPath('traces');
}

/** The Activity page's old pages (#1871): Events and the Event store's generic browser. */
export type OldActivityPage = 'events' | 'event-store';

/**
 * Where a link to an old Activity page goes: the Activity page, its query kept. Events opens
 * as it was (its query names no view); the Event store opens Types, or the event its `item`
 * named in Events.
 */
export function movedActivityPath(old: OldActivityPage, params: URLSearchParams): string {
  const rest = new URLSearchParams(params);
  if (old === 'event-store') {
    const item = rest.get('item');
    rest.delete('item');
    rest.delete('in');
    if (item) {
      rest.set('view', 'events');
      rest.set('event', item);
    } else if (!rest.has('view')) {
      rest.set('view', 'types');
    }
  }
  const query = rest.toString();
  return query ? `${ACTIVITY_PATH}?${query}` : ACTIVITY_PATH;
}

/** Access › Audit, removed (#1862): its changes are Activity's Administration filter. */
export const OLD_AUDIT_PATH = `${PLATFORM_ACCESS_PATH}/audit`;

/**
 * Where a link to Access › Audit goes (#1862): Activity's Events under its Administration filter
 * (`scope=admin`), its filters, search and open change kept (the same URL keys). An old Roles &
 * permissions `section=audit` goes there too.
 */
export function movedAuditPath(params: URLSearchParams): string {
  const rest = new URLSearchParams(params);
  rest.delete('section');
  rest.delete('view');
  rest.delete('scope');
  const query = new URLSearchParams([['view', 'events'], ['scope', 'admin'], ...rest]);
  return `${ACTIVITY_PATH}?${query.toString()}`;
}

/**
 * Where a link to the old Activity log page goes: Requests (#1873), its query kept. The data
 * browser's place in it reads as the Requests page's: an actor (`in`) narrows the requests to
 * it, an event (`item`, `<encoded actor>/<seq>`) opens that request.
 */
export function movedRequestsPath(params: URLSearchParams): string {
  const rest = new URLSearchParams(params);
  const actor = rest.get('in');
  const item = rest.get('item');
  rest.delete('in');
  rest.delete('item');
  if (actor) rest.set('actor', safeDecode(actor));
  if (item) {
    const cut = item.lastIndexOf('/');
    rest.set('request', cut > 0 ? `${safeDecode(item.slice(0, cut))}${item.slice(cut)}` : safeDecode(item));
  }
  if ((actor || item) && !rest.has('view')) rest.set('view', 'requests');
  const query = rest.toString();
  const path = systemViewPath('requests');
  return query ? `${path}?${query}` : path;
}

/**
 * Where a link to the old Data tab (`?service=<name>&in=...&item=...`) goes now: that
 * service's page, the place in it kept; without a service, the first Data page.
 */
export function legacyDataPath(params: URLSearchParams): string {
  const rest = new URLSearchParams(params);
  const service = rest.get('service');
  rest.delete('service');
  const path = service ? servicePagePath(service) : servicePagePath('triple_store');
  const query = rest.toString();
  return query ? `${path}?${query}` : path;
}

/**
 * Where an old System link (`/workspace/<id>/admin/system?tab=<tab>`) goes now: the
 * tab's page, its other query parameters kept. Access is Platform › Access, Data the
 * service's page; a missing or unknown tab is the overview.
 */
export function legacySystemTabPath(params: URLSearchParams): string {
  const rest = new URLSearchParams(params);
  const tab = rest.get('tab');
  rest.delete('tab');
  if (tab === 'data') return legacyDataPath(rest);
  if (tab === 'traffic') return movedTracesPath('traffic', rest);
  const view = systemViewOf(tab);
  const path = tab === 'access' ? PLATFORM_ACCESS_PATH : systemViewPath(view && view !== 'events' ? view : 'overview');
  const query = rest.toString();
  return query ? `${path}?${query}` : path;
}

/** A page's `searchParams` (Next.js) as `URLSearchParams`, repeated keys kept. */
export function searchParamsQuery(search: Record<string, string | string[] | undefined>): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(search)) {
    for (const one of Array.isArray(value) ? value : value === undefined ? [] : [value]) params.append(key, one);
  }
  return params;
}
