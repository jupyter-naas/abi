/**
 * The Events tab as a database (the Vectors and Datasets pattern), without React: an event is
 * a row (its type, time, service, actor, workspace and seq), with table, list and graph views,
 * saved per scope. Its filters are the server's (`activity-facets`); its sort and grouping
 * order the events loaded (a graph draws them as BFO processes, unsorted and ungrouped).
 */
import { createSchema, type PropertyDef, type RecordGroup, type ViewConfig } from '@/components/database-view/model';
import type { DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { eventIdentity, type PlatformEvent } from '@/app/settings/system/events/bfo-event-projection';
import { eventActor, eventTime, isErrorType, typeLabel, typeService } from './activity-model';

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
}

export type EventKey = 'type' | 'time' | 'service' | 'actor' | 'workspace' | 'seq';
export type EventViewType = 'table' | 'list' | 'graph';
/** The views that list the events as rows (the database body's layouts). */
export type EventRowsType = Exclude<EventViewType, 'graph'>;

export function listsRows(view: ViewConfig<EventKey, EventViewType>): view is ViewConfig<EventKey, EventRowsType> {
  return view.type !== 'graph';
}

const text = (value: unknown): string | null => (typeof value === 'string' && value.trim() ? value.trim() : null);

export function eventRecord(event: PlatformEvent): EventRecord {
  const identity = eventIdentity(event);
  const actorId = eventActor(event);
  const workspaceId = text(event._workspace);
  return {
    uri: event._uri,
    event,
    typeUri: event._class_uri,
    type: typeLabel(event._class_uri),
    service: typeService(event._class_uri),
    actorId,
    actor: text(identity?.actor?.name) ?? actorId,
    workspaceId,
    workspace: text(identity?.workspace?.name) ?? workspaceId,
    time: eventTime(event),
    seq: typeof event._seq === 'number' ? event._seq : null,
    error: isErrorType(event._class_uri),
  };
}

const present = (value: string | null): string[] => (value ? [value] : []);

const PROPERTIES: PropertyDef<EventRecord, EventKey>[] = [
  { key: 'type', label: 'Type', type: 'title', values: (r) => [r.type] },
  { key: 'time', label: 'Time', type: 'date', values: (r) => present(r.time), sortValue: (r) => r.time ?? '' },
  { key: 'service', label: 'Service', type: 'select', values: (r) => [r.service] },
  { key: 'actor', label: 'Actor', type: 'select', values: (r) => present(r.actor) },
  { key: 'workspace', label: 'Workspace', type: 'select', values: (r) => present(r.workspace) },
  {
    key: 'seq',
    label: 'Seq',
    type: 'text',
    values: (r) => (r.seq === null ? [] : [String(r.seq)]),
    sortValue: (r) => (r.seq === null ? '' : String(r.seq).padStart(16, '0')),
  },
];

export const EVENTS_SCHEMA = createSchema<EventRecord, EventKey>(PROPERTIES);

/** The properties the server filters on. */
export const EVENT_FILTER_KEYS: EventKey[] = ['type', 'service', 'actor', 'workspace'];

const VIEW_TYPE_LABELS: Record<EventViewType, string> = { table: 'Table', list: 'List', graph: 'Graph' };

const DEFAULT_VISIBLE: Record<EventViewType, EventKey[]> = {
  table: ['time', 'service', 'actor', 'workspace', 'seq'],
  list: ['time', 'actor', 'workspace'],
  graph: [],
};

/** A set saved before the Graph was a view (version 1, #1920) gains one, once: the version
 *  saved with it then keeps a Graph view the person removed from coming back. */
function upgradeEventViews(
  views: ViewConfig<EventKey, EventViewType>[],
  from: number,
): (ViewConfig<EventKey, EventViewType> | Omit<ViewConfig<EventKey, EventViewType>, 'id'>)[] {
  if (from >= 2 || views.some((view) => view.type === 'graph')) return views;
  return [...views, EVENT_VIEWS.createView('graph', VIEW_TYPE_LABELS.graph)];
}

export const EVENT_VIEWS: DatabaseViewsOptions<EventKey, EventViewType> = {
  // The key keeps its `v1`: the sets saved under it carry their own version.
  storagePrefix: 'nexus.activity.events.views.v1',
  version: 2,
  upgrade: upgradeEventViews,
  viewTypeLabels: VIEW_TYPE_LABELS,
  propertyKeys: PROPERTIES.map((p) => p.key),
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
    EVENT_VIEWS.createView('table', 'Events'),
    { ...EVENT_VIEWS.createView('list', 'By service'), groupBy: 'service' },
    { ...EVENT_VIEWS.createView('list', 'By actor'), groupBy: 'actor' },
    EVENT_VIEWS.createView('graph', VIEW_TYPE_LABELS.graph),
  ],
};

/** The rows a view shows: the events loaded (the server applied the filters and the search),
 *  in its sort (none: as the server sent them, newest first), then in its groups. */
export function eventGroups(
  records: EventRecord[],
  view: ViewConfig<EventKey, EventViewType>,
): RecordGroup<EventRecord>[] {
  const sorted = view.sort ? EVENTS_SCHEMA.applySort(records, view.sort) : records;
  return EVENTS_SCHEMA.groupRecords(sorted, view.groupBy);
}
