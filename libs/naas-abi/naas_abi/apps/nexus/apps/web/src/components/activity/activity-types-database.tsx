'use client';

/**
 * The Types tab: every event type as a database (the Vectors and Datasets pattern): table and
 * list views, a search, filters, a sort and a grouping, saved per scope. A type is one row:
 * its domain, service, how many are stored and when the last one was. Opening a type shows
 * its events (the Events tab, filtered on it).
 */
import { useMemo, useState } from 'react';
import { Activity, LayoutGrid, List, Table2 } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type DatabaseSchema, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { absoluteTime } from '@/app/settings/system/data/data-model';
import type { ActivityScope, EventTypeRow } from './activity-types';

export interface TypeRecord {
  uri: string;
  label: string;
  /** The ontology the type is defined in: `abi` for the ABI namespace, else its host. */
  domain: string;
  service: string;
  count: number;
  lastAt: string | null;
  /** `registered` when its class is loaded, `logOnly` when only the log knows it. */
  origin: TypeOrigin;
}

export type TypeOrigin = 'registered' | 'logOnly';
export type TypeKey = 'label' | 'domain' | 'service' | 'count' | 'lastAt' | 'origin';
export type TypeViewType = 'table' | 'list' | 'gallery';

const ABI = 'http://ontology.naas.ai/abi/';

export function typeDomain(uri: string): string {
  if (uri.startsWith(ABI)) return 'abi';
  try {
    return new URL(uri).host || uri;
  } catch {
    return uri.split(':')[0] || uri;
  }
}

export function typeRecords(rows: EventTypeRow[]): TypeRecord[] {
  return rows.map((row) => ({
    uri: row.uri,
    label: row.label,
    domain: typeDomain(row.uri),
    service: row.service,
    count: row.count,
    lastAt: row.last_at,
    origin: row.registered ? 'registered' : 'logOnly',
  }));
}

const numberKey = (value: number): string => String(value).padStart(16, '0');

/** The Types database's words in the page's language (`activity.types.db`), and its numbers. */
export interface TypesText {
  property: (key: TypeKey) => string;
  viewType: (type: TypeViewType) => string;
  view: (name: 'table' | 'byService' | 'gallery') => string;
  origin: (origin: TypeOrigin) => string;
  number: (value: number) => string;
}

export function typesSchema(text: TypesText): DatabaseSchema<TypeRecord, TypeKey> {
  const label = text.property;
  return createSchema<TypeRecord, TypeKey>([
    { key: 'label', label: label('label'), type: 'title', values: (r) => [r.label] },
    { key: 'domain', label: label('domain'), type: 'select', values: (r) => [r.domain] },
    { key: 'service', label: label('service'), type: 'select', values: (r) => [r.service] },
    {
      key: 'count',
      label: label('count'),
      type: 'text',
      values: (r) => [text.number(r.count)],
      sortValue: (r) => numberKey(r.count),
    },
    {
      key: 'lastAt',
      label: label('lastAt'),
      type: 'date',
      values: (r) => (r.lastAt ? [r.lastAt] : []),
      sortValue: (r) => r.lastAt ?? '',
    },
    {
      key: 'origin',
      label: label('origin'),
      type: 'select',
      values: (r) => [text.origin(r.origin)],
      options: [text.origin('registered'), text.origin('logOnly')],
    },
  ]);
}

const TYPE_KEYS: TypeKey[] = ['label', 'domain', 'service', 'count', 'lastAt', 'origin'];
const VIEW_TYPE_LIST: TypeViewType[] = ['table', 'list', 'gallery'];

const DEFAULT_VISIBLE: Record<TypeViewType, TypeKey[]> = {
  table: ['domain', 'service', 'count', 'lastAt'],
  list: ['service', 'count', 'lastAt'],
  gallery: ['service', 'count', 'lastAt'],
};

export function typeViews(text: TypesText): DatabaseViewsOptions<TypeKey, TypeViewType> {
  const options: DatabaseViewsOptions<TypeKey, TypeViewType> = {
    storagePrefix: 'nexus.activity.types.views.v1',
    viewTypeLabels: Object.fromEntries(VIEW_TYPE_LIST.map((type) => [type, text.viewType(type)])) as Record<TypeViewType, string>,
    propertyKeys: TYPE_KEYS,
    titleKey: 'label',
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
      { ...options.createView('list', text.view('byService')), groupBy: 'service' },
      options.createView('gallery', text.view('gallery')),
    ],
  };
  return options;
}

const VIEW_TYPE_ICONS: Record<TypeViewType, ViewTypeDef<TypeViewType>['icon']> = { table: Table2, list: List, gallery: LayoutGrid };

/** In a component: the Types database's words and numbers in the page's language. */
export function useTypesText(): TypesText {
  const t = useTranslations('activity.types.db');
  const format = useFormatter();
  return useMemo(
    () => ({
      property: (key) => t(`properties.${key}`),
      viewType: (type) => t(`viewTypes.${type}`),
      view: (name) => t(`views.${name}`),
      origin: (origin) => t(`origins.${origin}`),
      number: (value) => format.number(value),
    }),
    [t, format],
  );
}

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function typeGroups(
  schema: DatabaseSchema<TypeRecord, TypeKey>,
  records: TypeRecord[],
  view: ViewConfig<TypeKey, TypeViewType>,
  search: string,
) {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
  return groupRecords(
    applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort),
    view.groupBy,
  );
}

function TypeValue({
  record,
  propertyKey,
  schema,
  timeZone,
}: {
  record: TypeRecord;
  propertyKey: TypeKey;
  schema: DatabaseSchema<TypeRecord, TypeKey>;
  timeZone?: string;
}) {
  const t = useTranslations('activity.types');
  const tc = useTranslations('common');
  if (propertyKey === 'lastAt') {
    return record.lastAt ? (
      <time dateTime={record.lastAt}>{absoluteTime(record.lastAt, timeZone)}</time>
    ) : (
      <span className="text-muted-foreground">{tc('never')}</span>
    );
  }
  const text = schema.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

export function ActivityTypesDatabase({
  scope,
  types,
  timeZone,
  onOpen,
}: {
  scope: ActivityScope;
  types: EventTypeRow[];
  timeZone?: string;
  /** Open a type: its events. */
  onOpen: (uri: string) => void;
}) {
  const t = useTranslations('activity.types');
  const text = useTypesText();
  const schema = useMemo(() => typesSchema(text), [text]);
  const views = useMemo(() => typeViews(text), [text]);
  const viewTypes = useMemo<ViewTypeDef<TypeViewType>[]>(
    () => VIEW_TYPE_LIST.map((type) => ({ type, label: text.viewType(type), icon: VIEW_TYPE_ICONS[type] })),
    [text],
  );
  const api = useDatabaseViews(scope, views);
  const [search, setSearch] = useState('');
  const records = useMemo(() => typeRecords(types), [types]);
  const view = api.activeView;
  const shown = useMemo(() => typeGroups(schema, records, view, search), [schema, records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return (
    <div className="activity-types" data-types="">
      <ViewBar
        api={api}
        schema={schema}
        viewTypes={viewTypes}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={count}
        countLabel={(n) => t('count', { count: n })}
        defaultFilterProperty="service"
        groupedTypes={[]}
        defaultGroupBy="service"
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
            getId={(record) => record.uri}
            onOpen={(record) => onOpen(record.uri)}
            renderCard={(record) => (
              <DataCard
                icon={Activity}
                title={record.label}
                titleHint={record.uri}
                badges={[<Badge key="service">{record.service}</Badge>]}
                facts={[
                  { id: 'count', label: text.property('count'), value: text.number(record.count) },
                  {
                    id: 'last',
                    label: text.property('lastAt'),
                    value: <TypeValue record={record} propertyKey="lastAt" schema={schema} timeZone={timeZone} />,
                  },
                ]}
                data-type={record.uri}
                aria-label={t('open', { name: record.label })}
                role="button"
                tabIndex={0}
                onClick={() => onOpen(record.uri)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    onOpen(record.uri);
                  }
                }}
              />
            )}
            renderValue={(record, key) => <TypeValue record={record} propertyKey={key} schema={schema} timeZone={timeZone} />}
          />
        )
      ) : null}
    </div>
  );
}
