/**
 * The Events tab as a database (the Vectors and Datasets pattern), without React: an event is
 * a row (its type, time, service, actor, workspace and seq), with table, list and graph views,
 * saved per scope. Its filters are the server's (`activity-facets`); its sort and grouping
 * order the events loaded (a graph draws them as BFO processes, unsorted and ungrouped).
 *
 * The Administration filter (`?scope=admin`, Access › Audit until #1862) is the same database
 * over the administration changes: its rows also say what was changed (operation, service,
 * resource) and how it ended, and its views, saved apart, start as a table of the changes,
 * newest first.
 */
import { createSchema, type DatabaseSchema, type PropertyDef, type RecordGroup, type ViewConfig } from '@/components/database-view/model';
import type { DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { eventIdentity, type PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { eventActor, eventTime, isErrorType, typeLabel, typeService } from './activity-model';
import type { ActivityScope } from './activity-types';

export interface EventRecord {
  uri: string;
  event: PlatformEvent;
  typeUri: string;
  /** The type's own name. */
  type: string;
  service: string;
  actorId: string | null;
  /** The actor's name when the identity graph knows it, else its id. */
  actor: string | null;
  workspaceId: string | null;
  workspace: string | null;
  time: string | null;
  seq: number | null;
  error: boolean;
  /** An administration change's (#1866): its operation, the service and the resource it
   *  changed, and how it ended (`requested`, `succeeded`, `failed (<error>)`); null on others. */
  operation: string | null;
  target: string | null;
  resource: string | null;
  outcome: string | null;
}

export type EventKey = 'type' | 'time' | 'service' | 'actor' | 'workspace' | 'seq' | AdminKey;
/** The administration changes' own properties (the Administration filter). */
export type AdminKey = 'operation' | 'target' | 'resource' | 'outcome';
export type EventViewType = 'table' | 'list' | 'graph';
/** The views that list the events as rows (the database body's layouts). */
export type EventRowsType = Exclude<EventViewType, 'graph'>;

export function listsRows(view: ViewConfig<EventKey, EventViewType>): view is ViewConfig<EventKey, EventRowsType> {
  return view.type !== 'graph';
}

const text = (value: unknown): string | null => (typeof value === 'string' && value.trim() ? value.trim() : null);

const PHASES = ['requested', 'succeeded', 'failed'];

/** How an administration change ended, as the Administration filter words it: its phase, a failure with
 *  its error type; null for an event that has none. */
export function changeOutcome(event: PlatformEvent): string | null {
  const phase = text(event.phase);
  if (!phase || !PHASES.includes(phase)) return null;
  const error = text(event.error_type);
  // The API's words: its phase, and the error type of a failure.
  return phase === 'failed' && error ? `${phase} (${error})` : phase;
}

/** An event as a row. Its type is named as the API names it (`labels`: "Other change" for an
 *  administration change no type names), else by its IRI. */
export function eventRecord(event: PlatformEvent, labels?: ReadonlyMap<string, string>): EventRecord {
  const identity = eventIdentity(event);
  const actorId = eventActor(event);
  const workspaceId = text(event._workspace);
  const outcome = changeOutcome(event);
  return {
    uri: event._uri,
    event,
    typeUri: event._class_uri,
    type: labels?.get(event._class_uri) || typeLabel(event._class_uri),
    service: typeService(event._class_uri),
    actorId,
    actor: text(identity?.actor?.name) ?? actorId,
    workspaceId,
    workspace: text(identity?.workspace?.name) ?? workspaceId,
    time: eventTime(event),
    seq: typeof event._seq === 'number' ? event._seq : null,
    error: isErrorType(event._class_uri) || outcome?.startsWith('failed') === true,
    operation: text(event.operation),
    target: text(event.target_service),
    resource: text(event.resource_id),
    outcome,
  };
}

const present = (value: string | null): string[] => (value ? [value] : []);

/** The default views' names (`activity.events.db.views` in the catalog). */
export type EventDefaultView = 'events' | 'changes' | 'byService' | 'byActor';

/** The database's words in the page's language: its properties, view layouts and default views. */
export interface EventsText {
  property: (key: EventKey) => string;
  viewType: (type: EventViewType) => string;
  view: (name: EventDefaultView) => string;
}

function properties(text: Pick<EventsText, 'property'>): PropertyDef<EventRecord, EventKey>[] {
  const label = text.property;
  return [
    { key: 'type', label: label('type'), type: 'title', values: (r) => [r.type] },
    { key: 'time', label: label('time'), type: 'date', values: (r) => present(r.time), sortValue: (r) => r.time ?? '' },
    { key: 'service', label: label('service'), type: 'select', values: (r) => [r.service] },
    { key: 'actor', label: label('actor'), type: 'select', values: (r) => present(r.actor) },
    { key: 'workspace', label: label('workspace'), type: 'select', values: (r) => present(r.workspace) },
    {
      key: 'seq',
      label: label('seq'),
      type: 'text',
      values: (r) => (r.seq === null ? [] : [String(r.seq)]),
      sortValue: (r) => (r.seq === null ? '' : String(r.seq).padStart(16, '0')),
    },
  ];
}

function adminProperties(text: Pick<EventsText, 'property'>): PropertyDef<EventRecord, EventKey>[] {
  const label = text.property;
  return [
    ...properties(text),
    { key: 'operation', label: label('operation'), type: 'select', values: (r) => present(r.operation) },
    { key: 'target', label: label('target'), type: 'select', values: (r) => present(r.target) },
    { key: 'resource', label: label('resource'), type: 'text', values: (r) => present(r.resource) },
    { key: 'outcome', label: label('outcome'), type: 'select', values: (r) => present(r.outcome) },
  ];
}

export function eventsSchema(text: Pick<EventsText, 'property'>): DatabaseSchema<EventRecord, EventKey> {
  return createSchema<EventRecord, EventKey>(properties(text));
}

export function adminEventsSchema(text: Pick<EventsText, 'property'>): DatabaseSchema<EventRecord, EventKey> {
  return createSchema<EventRecord, EventKey>(adminProperties(text));
}

/** Sorting and grouping need no names: the schema `eventGroups` falls back on. */
const SORTING_SCHEMA = eventsSchema({ property: (key) => key });
const EVENT_KEYS = properties({ property: (key) => key }).map((p) => p.key);
const ADMIN_EVENT_KEYS = adminProperties({ property: (key) => key }).map((p) => p.key);

/** The properties the server filters on. */
export const EVENT_FILTER_KEYS: EventKey[] = ['type', 'service', 'actor', 'workspace'];

const VIEW_TYPES: EventViewType[] = ['table', 'list', 'graph'];

function viewTypeLabels(text: EventsText): Record<EventViewType, string> {
  return Object.fromEntries(VIEW_TYPES.map((type) => [type, text.viewType(type)])) as Record<EventViewType, string>;
}

const DEFAULT_VISIBLE: Record<EventViewType, EventKey[]> = {
  table: ['time', 'service', 'actor', 'workspace', 'seq'],
  list: ['time', 'actor', 'workspace'],
  graph: [],
};

/** The storage key of both scopes' views (`useDatabaseViews` keys them by scope); it keeps its
 *  `v1`: the sets saved under it carry their own version. */
export const EVENT_VIEWS_STORAGE = 'nexus.activity.events.views.v1';

/** The whole log's views. A set saved before the Graph was a view (version 1, #1920) gains one,
 *  once: the version saved with it then keeps a Graph view the person removed from coming back. */
export function eventViews(text: EventsText): DatabaseViewsOptions<EventKey, EventViewType> {
  const labels = viewTypeLabels(text);
  const options: DatabaseViewsOptions<EventKey, EventViewType> = {
    storagePrefix: EVENT_VIEWS_STORAGE,
    version: 2,
    upgrade: (views, from) => {
      if (from >= 2 || views.some((view) => view.type === 'graph')) return views;
      return [...views, options.createView('graph', labels.graph)];
    },
    viewTypeLabels: labels,
    propertyKeys: EVENT_KEYS,
    titleKey: 'type',
    createView: (type, name) => ({
      name,
      type,
      visible: [...DEFAULT_VISIBLE[type]],
      filters: [],
      // Newest first: the order the log keeps (two events can share a time, never a seq).
      sort: { property: 'seq', direction: 'desc' },
      groupBy: null,
    }),
    defaultViews: () => [
      options.createView('table', text.view('events')),
      { ...options.createView('list', text.view('byService')), groupBy: 'service' },
      { ...options.createView('list', text.view('byActor')), groupBy: 'actor' },
      options.createView('graph', labels.graph),
    ],
  };
  return options;
}

const ADMIN_VISIBLE: Record<EventViewType, EventKey[]> = {
  table: ['time', 'actor', 'service', 'target', 'operation', 'resource', 'outcome'],
  list: ['time', 'actor', 'outcome'],
  graph: [],
};

/** The Administration filter's views (#1875), saved apart from the whole log's
 *  (`useDatabaseViews` keys them by scope): a table of the changes first, newest first by time
 *  (a change copied from the former audit table came into the log after newer ones). */
export function adminEventViews(text: EventsText): DatabaseViewsOptions<EventKey, EventViewType> {
  const labels = viewTypeLabels(text);
  const options: DatabaseViewsOptions<EventKey, EventViewType> = {
    storagePrefix: EVENT_VIEWS_STORAGE,
    version: 1,
    viewTypeLabels: labels,
    propertyKeys: ADMIN_EVENT_KEYS,
    titleKey: 'type',
    createView: (type, name) => ({
      name,
      type,
      visible: [...ADMIN_VISIBLE[type]],
      filters: [],
      sort: { property: 'time', direction: 'desc' },
      groupBy: null,
    }),
    defaultViews: () => [
      options.createView('table', text.view('changes')),
      { ...options.createView('list', text.view('byService')), groupBy: 'service' },
      { ...options.createView('list', text.view('byActor')), groupBy: 'actor' },
      options.createView('graph', labels.graph),
    ],
  };
  return options;
}

/** What a scope's database is: its properties and its views (what it calls a row, and what it
 *  says when empty, are `activity.events.db` messages by scope). */
export interface EventsDatabase {
  schema: DatabaseSchema<EventRecord, EventKey>;
  views: DatabaseViewsOptions<EventKey, EventViewType>;
}

export function eventsDatabase(scope: ActivityScope, text: EventsText): EventsDatabase {
  return scope === 'admin'
    ? { schema: adminEventsSchema(text), views: adminEventViews(text) }
    : { schema: eventsSchema(text), views: eventViews(text) };
}

/** The rows a view shows: the events loaded (the server applied the filters and the search),
 *  in its sort (none: as the server sent them, newest first), then in its groups. */
export function eventGroups(
  records: EventRecord[],
  view: ViewConfig<EventKey, EventViewType>,
  schema: DatabaseSchema<EventRecord, EventKey> = SORTING_SCHEMA,
): RecordGroup<EventRecord>[] {
  const sorted = view.sort ? schema.applySort(records, view.sort) : records;
  return schema.groupRecords(sorted, view.groupBy);
}
