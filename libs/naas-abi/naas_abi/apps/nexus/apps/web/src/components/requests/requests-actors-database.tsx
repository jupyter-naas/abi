'use client';

/**
 * The Actors tab: who called the API in the frame, as a database (the Activity Types pattern):
 * table, list and gallery views, a search, filters, a sort and a grouping, saved per scope. An
 * actor is one row: its kind, requests, failures, p95 and last call. Opening one shows its
 * requests (the Requests tab, narrowed to it).
 */
import { useMemo, useState } from 'react';
import { LayoutGrid, List, Table2, UserRound } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import { actorLabel, formatDuration } from './requests-model';
import type { RequestActor, RequestsScope } from './requests-types';

export interface ActorRecord {
  actor: string;
  name: string;
  kind: string;
  count: number;
  errors: number;
  p95: number | null;
  lastAt: string;
}

export type ActorKey = 'name' | 'kind' | 'count' | 'errors' | 'p95' | 'lastAt';
export type ActorViewType = 'table' | 'list' | 'gallery';

export function actorRecords(rows: RequestActor[]): ActorRecord[] {
  return rows.map((row) => ({
    actor: row.actor,
    name: actorLabel(row),
    kind: row.kind,
    count: row.count,
    errors: row.errors,
    p95: row.p95_ms,
    lastAt: row.last_at,
  }));
}

const numberKey = (value: number): string => String(Math.round(value)).padStart(16, '0');

const PROPERTIES: PropertyDef<ActorRecord, ActorKey>[] = [
  { key: 'name', label: 'Actor', type: 'title', values: (r) => [r.name] },
  { key: 'kind', label: 'Kind', type: 'select', values: (r) => [r.kind] },
  {
    key: 'count',
    label: 'Requests',
    type: 'text',
    values: (r) => [r.count.toLocaleString('en-US')],
    sortValue: (r) => numberKey(r.count),
  },
  {
    key: 'errors',
    label: 'Server errors',
    type: 'text',
    values: (r) => [r.errors.toLocaleString('en-US')],
    sortValue: (r) => numberKey(r.errors),
  },
  {
    key: 'p95',
    label: 'p95',
    type: 'text',
    values: (r) => (r.p95 === null ? [] : [formatDuration(r.p95)]),
    sortValue: (r) => numberKey(r.p95 ?? 0),
  },
  { key: 'lastAt', label: 'Last call', type: 'date', values: (r) => [r.lastAt], sortValue: (r) => r.lastAt },
];

export const ACTORS_SCHEMA = createSchema<ActorRecord, ActorKey>(PROPERTIES);

const VIEW_TYPE_LABELS: Record<ActorViewType, string> = { table: 'Table', list: 'List', gallery: 'Gallery' };

const DEFAULT_VISIBLE: Record<ActorViewType, ActorKey[]> = {
  table: ['kind', 'count', 'errors', 'p95', 'lastAt'],
  list: ['kind', 'count', 'lastAt'],
  gallery: ['kind', 'count', 'lastAt'],
};

export const ACTOR_VIEWS: DatabaseViewsOptions<ActorKey, ActorViewType> = {
  storagePrefix: 'nexus.requests.actors.views.v1',
  viewTypeLabels: VIEW_TYPE_LABELS,
  propertyKeys: PROPERTIES.map((p) => p.key),
  titleKey: 'name',
  createView: (type, name) => ({
    name,
    type,
    visible: [...DEFAULT_VISIBLE[type]],
    filters: [],
    sort: { property: 'count', direction: 'desc' },
    groupBy: null,
  }),
  defaultViews: () => [
    ACTOR_VIEWS.createView('table', 'Table'),
    { ...ACTOR_VIEWS.createView('list', 'By kind'), groupBy: 'kind' },
    ACTOR_VIEWS.createView('gallery', 'Gallery'),
  ],
};

const VIEW_TYPES: ViewTypeDef<ActorViewType>[] = [
  { type: 'table', label: VIEW_TYPE_LABELS.table, icon: Table2 },
  { type: 'list', label: VIEW_TYPE_LABELS.list, icon: List },
  { type: 'gallery', label: VIEW_TYPE_LABELS.gallery, icon: LayoutGrid },
];

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function actorGroups(records: ActorRecord[], view: ViewConfig<ActorKey, ActorViewType>, search: string) {
  const { applyFilters, applySearch, applySort, groupRecords } = ACTORS_SCHEMA;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

function ActorValue({ record, propertyKey, timeZone }: { record: ActorRecord; propertyKey: ActorKey; timeZone?: string }) {
  if (propertyKey === 'lastAt') return <time dateTime={record.lastAt}>{absoluteTime(record.lastAt, timeZone)}</time>;
  const text = ACTORS_SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

export function RequestsActorsDatabase({
  scope,
  actors,
  timeZone,
  onOpen,
}: {
  scope: RequestsScope;
  actors: RequestActor[];
  timeZone?: string;
  /** Open an actor: its requests. */
  onOpen: (actor: string) => void;
}) {
  const api = useDatabaseViews(scope, ACTOR_VIEWS);
  const [search, setSearch] = useState('');
  const records = useMemo(() => actorRecords(actors), [actors]);
  const view = api.activeView;
  const shown = useMemo(() => actorGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return (
    <div className="activity-types" data-actors="">
      <ViewBar
        api={api}
        schema={ACTORS_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={count}
        countLabel={(n) => `${n.toLocaleString('en-US')} ${n === 1 ? 'actor' : 'actors'}`}
        defaultFilterProperty="kind"
        groupedTypes={[]}
        defaultGroupBy="kind"
        iconOnly
        singleRow
        flush
      />
      {api.hydrated ? (
        count === 0 ? (
          <p className="activity-list-meta p-4">No actor in this frame matches this view.</p>
        ) : (
          <DatabaseBody
            schema={ACTORS_SCHEMA}
            view={view}
            groups={shown}
            facetRecords={records}
            onViewChange={api.updateActiveView}
            getId={(record) => record.actor}
            onOpen={(record) => onOpen(record.actor)}
            renderCard={(record) => (
              <DataCard
                icon={UserRound}
                title={record.name}
                titleHint={record.actor}
                badges={[<Badge key="kind">{record.kind}</Badge>]}
                facts={[
                  { id: 'count', label: 'Requests', value: record.count.toLocaleString('en-US') },
                  { id: 'last', label: 'Last call', value: <ActorValue record={record} propertyKey="lastAt" timeZone={timeZone} /> },
                ]}
                data-actor={record.actor}
                aria-label={`Open ${record.name}`}
                role="button"
                tabIndex={0}
                onClick={() => onOpen(record.actor)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    onOpen(record.actor);
                  }
                }}
              />
            )}
            renderValue={(record, key) => <ActorValue record={record} propertyKey={key} timeZone={timeZone} />}
          />
        )
      ) : null}
    </div>
  );
}
