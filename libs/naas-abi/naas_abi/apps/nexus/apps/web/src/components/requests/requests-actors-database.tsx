'use client';

/**
 * The Actors tab: who called the API in the frame, as a database (the Activity Types pattern):
 * table, list and gallery views, a search, filters, a sort and a grouping, saved per scope. An
 * actor is one row: its kind, requests, failures, p95 and last call. Opening one shows its
 * requests (the Requests tab, narrowed to it).
 */
import { useMemo, useState } from 'react';
import { LayoutGrid, List, Table2, UserRound } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type DatabaseSchema, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import type { Formatter } from '@/i18n/format';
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

/** The Actors database's words in the page's language (`requests.actors.db`), and its numbers. */
export interface ActorsText {
  property: (key: ActorKey) => string;
  viewType: (type: ActorViewType) => string;
  view: (name: 'table' | 'byKind' | 'gallery') => string;
  format: Formatter;
}

export function actorsSchema(text: ActorsText): DatabaseSchema<ActorRecord, ActorKey> {
  const label = text.property;
  const { format } = text;
  return createSchema<ActorRecord, ActorKey>([
    { key: 'name', label: label('name'), type: 'title', values: (r) => [r.name] },
    { key: 'kind', label: label('kind'), type: 'select', values: (r) => [r.kind] },
    {
      key: 'count',
      label: label('count'),
      type: 'text',
      values: (r) => [format.number(r.count)],
      sortValue: (r) => numberKey(r.count),
    },
    {
      key: 'errors',
      label: label('errors'),
      type: 'text',
      values: (r) => [format.number(r.errors)],
      sortValue: (r) => numberKey(r.errors),
    },
    {
      key: 'p95',
      label: label('p95'),
      type: 'text',
      values: (r) => (r.p95 === null ? [] : [formatDuration(format, r.p95)]),
      sortValue: (r) => numberKey(r.p95 ?? 0),
    },
    { key: 'lastAt', label: label('lastAt'), type: 'date', values: (r) => [r.lastAt], sortValue: (r) => r.lastAt },
  ]);
}

const ACTOR_KEYS: ActorKey[] = ['name', 'kind', 'count', 'errors', 'p95', 'lastAt'];
const VIEW_TYPE_LIST: ActorViewType[] = ['table', 'list', 'gallery'];

const DEFAULT_VISIBLE: Record<ActorViewType, ActorKey[]> = {
  table: ['kind', 'count', 'errors', 'p95', 'lastAt'],
  list: ['kind', 'count', 'lastAt'],
  gallery: ['kind', 'count', 'lastAt'],
};

export function actorViews(text: ActorsText): DatabaseViewsOptions<ActorKey, ActorViewType> {
  const options: DatabaseViewsOptions<ActorKey, ActorViewType> = {
    storagePrefix: 'nexus.requests.actors.views.v1',
    viewTypeLabels: Object.fromEntries(VIEW_TYPE_LIST.map((type) => [type, text.viewType(type)])) as Record<ActorViewType, string>,
    propertyKeys: ACTOR_KEYS,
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
      options.createView('table', text.view('table')),
      { ...options.createView('list', text.view('byKind')), groupBy: 'kind' },
      options.createView('gallery', text.view('gallery')),
    ],
  };
  return options;
}

const VIEW_TYPE_ICONS: Record<ActorViewType, ViewTypeDef<ActorViewType>['icon']> = { table: Table2, list: List, gallery: LayoutGrid };

/** In a component: the Actors database's words and numbers in the page's language. */
export function useActorsText(): ActorsText {
  const t = useTranslations('requests.actors.db');
  const format = useFormatter();
  return useMemo(
    () => ({
      property: (key) => t(`properties.${key}`),
      viewType: (type) => t(`viewTypes.${type}`),
      view: (name) => t(`views.${name}`),
      format,
    }),
    [t, format],
  );
}

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function actorGroups(
  schema: DatabaseSchema<ActorRecord, ActorKey>,
  records: ActorRecord[],
  view: ViewConfig<ActorKey, ActorViewType>,
  search: string,
) {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

function ActorValue({
  record,
  propertyKey,
  schema,
  timeZone,
}: {
  record: ActorRecord;
  propertyKey: ActorKey;
  schema: DatabaseSchema<ActorRecord, ActorKey>;
  timeZone?: string;
}) {
  if (propertyKey === 'lastAt') return <time dateTime={record.lastAt}>{absoluteTime(record.lastAt, timeZone)}</time>;
  const text = schema.propertyText(record, propertyKey);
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
  const t = useTranslations('requests.actors');
  const text = useActorsText();
  const schema = useMemo(() => actorsSchema(text), [text]);
  const views = useMemo(() => actorViews(text), [text]);
  const viewTypes = useMemo<ViewTypeDef<ActorViewType>[]>(
    () => VIEW_TYPE_LIST.map((type) => ({ type, label: text.viewType(type), icon: VIEW_TYPE_ICONS[type] })),
    [text],
  );
  const api = useDatabaseViews(scope, views);
  const [search, setSearch] = useState('');
  const records = useMemo(() => actorRecords(actors), [actors]);
  const view = api.activeView;
  const shown = useMemo(() => actorGroups(schema, records, view, search), [schema, records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return (
    <div className="activity-types" data-actors="">
      <ViewBar
        api={api}
        schema={schema}
        viewTypes={viewTypes}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={count}
        countLabel={(n) => t('count', { count: n })}
        defaultFilterProperty="kind"
        groupedTypes={[]}
        defaultGroupBy="kind"
        iconOnly
        singleRow
        flush
      />
      {api.hydrated ? (
        count === 0 ? (
          <p className="activity-list-meta p-4">{t('noMatch')}</p>
        ) : (
          <DatabaseBody
            schema={schema}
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
                  { id: 'count', label: text.property('count'), value: text.format.number(record.count) },
                  {
                    id: 'last',
                    label: text.property('lastAt'),
                    value: <ActorValue record={record} propertyKey="lastAt" schema={schema} timeZone={timeZone} />,
                  },
                ]}
                data-actor={record.actor}
                aria-label={t('open', { name: record.name })}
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
            renderValue={(record, key) => <ActorValue record={record} propertyKey={key} schema={schema} timeZone={timeZone} />}
          />
        )
      ) : null}
    </div>
  );
}
