/**
 * What each IAM action emits (#1869, S7 of the Activity ↔ Permissions epic): the event types its
 * catalog names (`ActionSpec.events`, the reverse of `abi:realizesAction`). Access › Core Services
 * and Modules read it once per page (`GET /api/admin/events/emits?service=…`) and link each type to
 * Activity, narrowed to it. Not counted: the server reads the catalogs only, never the event log
 * (Activity › Types has the counts).
 * Without React.
 */
import { authFetch } from '@/stores/auth';
import type { Fetch, Result } from '@/app/settings/system/data/data-api';
import { ACTIVITY_PATH } from '@/app/settings/system/system-tabs';
import { call } from './activity-api';
import { noFacets, withFacet } from './activity-facets';
import { DEFAULT_WINDOW, activityQuery } from './activity-model';
import { EVENTS_API } from './activity-types';

/** An action of a catalog, with the event types it names. */
export interface EmittingAction {
  /** `<service>:<Action>`, what a policy names. */
  action: string;
  service: string;
  name: string;
  level: string;
  resource_types: string[];
  /** The event types' IRIs; empty for an action that records none of its own (a read). */
  events: string[];
  /** A keep-alive repeated every few seconds (a lease renewal): only its refusals are recorded. */
  heartbeat?: boolean;
}

/** An event type an action emits (a type can be emitted by several, as `KeyValueSet` by `Set`
 *  and `SetIfNotExists`). */
export interface EmittedType {
  event_type: string;
  label: string;
  service: string;
}

/** `GET /api/admin/events/emits`. */
export interface ActionEmits {
  actions: EmittingAction[];
  types: EmittedType[];
}

export interface ActionEmitsApi {
  read(services: string[]): Promise<Result<ActionEmits>>;
}

/** The route's address for `services` (every catalog's without one). */
export function emitsPath(services: string[]): string {
  const params = new URLSearchParams();
  for (const service of [...new Set(services)].sort()) if (service) params.append('service', service);
  const query = params.toString();
  return `${EVENTS_API}/emits${query ? `?${query}` : ''}`;
}

export function createActionEmitsApi(fetcher: Fetch = authFetch): ActionEmitsApi {
  return { read: (services) => call<ActionEmits>(fetcher, emitsPath(services)) };
}

/** The answer read by action: the types each emits. */
export interface EmitsIndex {
  /** Whether the catalogs know the action (an unknown one shows nothing). */
  knows(action: string): boolean;
  /** The types it emits, by label. */
  of(action: string): EmittedType[];
  /** What is said of an action that emits no type of its own. */
  without(action: string): string;
}

/** IAM records an allowed write or admin action (`ActionPerformed`), never an allowed read nor a
 *  heartbeat's runs. */
export function withoutEvents(level: string | undefined, heartbeat = false): string {
  if (heartbeat) return 'No event: a heartbeat, only its refusals are recorded (ActionDenied)';
  return level === 'write' || level === 'admin'
    ? 'No event of its own: IAM records it as ActionPerformed'
    : 'No event: an allowed read is not recorded';
}

export function emitsIndex(answer: ActionEmits): EmitsIndex {
  const types = new Map(answer.types.map((t) => [t.event_type, t]));
  const byAction = new Map<string, EmittedType[]>();
  const levels = new Map(answer.actions.map((a) => [a.action, a.level]));
  const heartbeats = new Set(answer.actions.filter((a) => a.heartbeat).map((a) => a.action));
  for (const action of answer.actions) {
    const emitted = action.events.map(
      (iri) => types.get(iri) ?? { event_type: iri, label: iri.split(/[/#]/).pop() || iri, service: '' },
    );
    emitted.sort((a, b) => a.label.localeCompare(b.label));
    byAction.set(action.action, emitted);
  }
  return {
    knows: (action) => byAction.has(action),
    of: (action) => byAction.get(action) ?? [],
    without: (action) => withoutEvents(levels.get(action), heartbeats.has(action)),
  };
}

/** Activity's Events, narrowed to one event type. */
export function activityTypeHref(eventType: string): string {
  const query = activityQuery({
    view: 'events',
    scope: 'platform',
    facets: withFacet(noFacets(), 'type', [eventType]),
    q: '',
    event: null,
    window: DEFAULT_WINDOW,
    offset: 0,
  });
  return `${ACTIVITY_PATH}?${query}`;
}

/** A chip's tip: where it leads. */
export function emittedTitle(type: EmittedType): string {
  return `${type.label}: open its events in Activity.`;
}
