'use client';

/**
 * The Types tab: every event type as a database (the Vectors and Datasets pattern): table and
 * list views, a search, filters, a sort and a grouping, saved per scope. A type is one row:
 * its domain, service, how many are stored and when the last one was. Opening a type shows
 * its events (the Events tab, filtered on it).
 */
import { useMemo, useState } from 'react';
import { Activity, LayoutGrid, List, Table2 } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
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
  /** "Registered" when its class is loaded, "Log only" when only the log knows it. */
  origin: string;
}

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
    origin: row.registered ? 'Registered' : 'Log only',
  }));
}

const numberKey = (value: number): string => String(value).padStart(16, '0');

const PROPERTIES: PropertyDef<TypeRecord, TypeKey>[] = [
  { key: 'label', label: 'Type', type: 'title', values: (r) => [r.label] },
  { key: 'domain', label: 'Domain', type: 'select', values: (r) => [r.domain] },
  { key: 'service', label: 'Service', type: 'select', values: (r) => [r.service] },
  {
    key: 'count',
    label: 'Stored',
    type: 'text',
    values: (r) => [r.count.toLocaleString('en-US')],
    sortValue: (r) => numberKey(r.count),
  },
  {
    key: 'lastAt',
    label: 'Last seen',
    type: 'date',
    values: (r) => (r.lastAt ? [r.lastAt] : []),
    sortValue: (r) => r.lastAt ?? '',
  },
  { key: 'origin', label: 'Origin', type: 'select', values: (r) => [r.origin], options: ['Registered', 'Log only'] },
];

export const TYPES_SCHEMA = createSchema<TypeRecord, TypeKey>(PROPERTIES);

const VIEW_TYPE_LABELS: Record<TypeViewType, string> = { table: 'Table', list: 'List', gallery: 'Gallery' };

const DEFAULT_VISIBLE: Record<TypeViewType, TypeKey[]> = {
  table: ['domain', 'service', 'count', 'lastAt'],
  list: ['service', 'count', 'lastAt'],
  gallery: ['service', 'count', 'lastAt'],
};

export const TYPE_VIEWS: DatabaseViewsOptions<TypeKey, TypeViewType> = {
  storagePrefix: 'nexus.activity.types.views.v1',
  viewTypeLabels: VIEW_TYPE_LABELS,
  propertyKeys: PROPERTIES.map((p) => p.key),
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
    TYPE_VIEWS.createView('table', 'Table'),
    { ...TYPE_VIEWS.createView('list', 'By service'), groupBy: 'service' },
    TYPE_VIEWS.createView('gallery', 'Gallery'),
  ],
};

const VIEW_TYPES: ViewTypeDef<TypeViewType>[] = [
  { type: 'table', label: VIEW_TYPE_LABELS.table, icon: Table2 },
  { type: 'list', label: VIEW_TYPE_LABELS.list, icon: List },
  { type: 'gallery', label: VIEW_TYPE_LABELS.gallery, icon: LayoutGrid },
];

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function typeGroups(records: TypeRecord[], view: ViewConfig<TypeKey, TypeViewType>, search: string) {
  const { applyFilters, applySearch, applySort, groupRecords } = TYPES_SCHEMA;
  return groupRecords(
    applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort),
    view.groupBy,
  );
}

function TypeValue({ record, propertyKey, timeZone }: { record: TypeRecord; propertyKey: TypeKey; timeZone?: string }) {
  if (propertyKey === 'lastAt') {
    return record.lastAt ? (
      <time dateTime={record.lastAt}>{absoluteTime(record.lastAt, timeZone)}</time>
    ) : (
      <span className="text-muted-foreground">Never</span>
    );
  }
  const text = TYPES_SCHEMA.propertyText(record, propertyKey);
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
  const api = useDatabaseViews(scope, TYPE_VIEWS);
  const [search, setSearch] = useState('');
  const records = useMemo(() => typeRecords(types), [types]);
  const view = api.activeView;
  const shown = useMemo(() => typeGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return (
    <div className="activity-types" data-types="">
      <ViewBar
        api={api}
        schema={TYPES_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={count}
        countLabel={(n) => `${n.toLocaleString('en-US')} ${n === 1 ? 'type' : 'types'}`}
        defaultFilterProperty="service"
        groupedTypes={[]}
        defaultGroupBy="service"
        iconOnly
        singleRow
        flush
      />
      {api.hydrated ? (
        count === 0 ? (
          <p className="activity-list-meta p-4">No event type matches this view. Change the search or the filters.</p>
        ) : (
          <DatabaseBody
            schema={TYPES_SCHEMA}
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
                  { id: 'count', label: 'Stored', value: record.count.toLocaleString('en-US') },
                  { id: 'last', label: 'Last seen', value: <TypeValue record={record} propertyKey="lastAt" timeZone={timeZone} /> },
                ]}
                data-type={record.uri}
                aria-label={`Open ${record.label}`}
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
            renderValue={(record, key) => <TypeValue record={record} propertyKey={key} timeZone={timeZone} />}
          />
        )
      ) : null}
    </div>
  );
}
