/**
 * What each IAM action emits (#1869, S7 of the Activity ↔ Permissions epic): the event types its
 * catalog names (`ActionSpec.events`, the reverse of `abi:realizesAction`), each with how many the
 * event log holds and when the last one was. Access › Core Services and Modules read it once per
 * page (`GET /api/admin/events/emits?service=…`) and link each type to Activity, narrowed to it.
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
}

/** An event type an action emits, counted in the log: every stored one, whichever action
 *  emitted it (a type can be emitted by several, as `KeyValueSet` by `Set` and `SetIfNotExists`). */
export interface EmittedType {
  event_type: string;
  label: string;
  service: string;
  count: number;
  /** When the last one was; null with none stored. */
  last_at: string | null;
}

/** `GET /api/admin/events/emits`. */
export interface ActionEmits {
  actions: EmittingAction[];
  types: EmittedType[];
  /** False when the log could not be read: the counts are then unknown. */
  counted: boolean;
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

/** The answer read by action: the types each emits, and whether they were counted. */
export interface EmitsIndex {
  counted: boolean;
  /** Whether the catalogs know the action (an unknown one shows nothing). */
  knows(action: string): boolean;
  /** The types it emits, by label. */
  of(action: string): EmittedType[];
  /** What is said of an action that emits no type of its own. */
  without(action: string): string;
}

/** IAM records an allowed write or admin action (`ActionPerformed`), never an allowed read. */
export function withoutEvents(level: string | undefined): string {
  return level === 'write' || level === 'admin'
    ? 'No event of its own: IAM records it as ActionPerformed'
    : 'No event: an allowed read is not recorded';
}

export function emitsIndex(answer: ActionEmits): EmitsIndex {
  const types = new Map(answer.types.map((t) => [t.event_type, t]));
  const byAction = new Map<string, EmittedType[]>();
  const levels = new Map(answer.actions.map((a) => [a.action, a.level]));
  for (const action of answer.actions) {
    const emitted = action.events.map(
      (iri) => types.get(iri) ?? { event_type: iri, label: iri.split(/[/#]/).pop() || iri, service: '', count: 0, last_at: null },
    );
    emitted.sort((a, b) => a.label.localeCompare(b.label));
    byAction.set(action.action, emitted);
  }
  return {
    counted: answer.counted,
    knows: (action) => byAction.has(action),
    of: (action) => byAction.get(action) ?? [],
    without: (action) => withoutEvents(levels.get(action)),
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

/** A chip's text: its label, and its count when counted ("KeyValueSet · 1,204"). */
export function emittedText(type: EmittedType, counted: boolean): string {
  return counted ? `${type.label} · ${type.count.toLocaleString('en-US')}` : type.label;
}

/** A chip's tip: what the count is, and the last one. */
export function emittedTitle(type: EmittedType, counted: boolean, when: (iso: string) => string = (iso) => iso): string {
  if (!counted) return `${type.label}: the event log could not be read. Open it in Activity.`;
  if (type.count === 0) return `${type.label}: none in the event log yet. Open it in Activity.`;
  const stored = `${type.count.toLocaleString('en-US')} in the event log, every action that emits it`;
  return `${type.label}: ${stored}; last ${type.last_at ? when(type.last_at) : 'unknown'}. Open them in Activity.`;
}
