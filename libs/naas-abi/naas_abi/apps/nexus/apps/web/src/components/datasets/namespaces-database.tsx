'use client';

/**
 * A workspace's namespaces as a database (the Apps pattern, `components/database-view`):
 * gallery, table and list views, a search, filters, a sort, a grouping and the properties
 * shown, saved per workspace. A namespace is one row, its figures read off its tables.
 */
import { useMemo, useState, type ReactNode } from 'react';
import { LayoutGrid, List, Table2 } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { createSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { TableChips } from './dataset-cards';
import { formatMo, formatRows, namespaceSubtitle, sumKnown, tableChips } from './datasets-model';
import type { DatasetInfo } from './datasets-types';
import './datasets.css';

export interface NamespaceRecord {
  name: string;
  tables: DatasetInfo[];
  /** Null when no table of it was counted (yet). */
  rows: number | null;
  sizeBytes: number | null;
  /** The last change of any of its tables (ISO), null when unknown. */
  updatedAt: string | null;
  /** The module that publishes it, null when none clearly does. */
  module: string | null;
}

export type NamespaceKey = 'name' | 'tables' | 'count' | 'rows' | 'volume' | 'updated' | 'module';
export type NamespaceViewType = 'gallery' | 'table' | 'list';

const one = (value: string | null | undefined): string[] => (value ? [value] : []);
/** Numbers sort as numbers: zero-padded, unknown first. */
const numberKey = (value: number | null): string => (value === null ? '' : String(value).padStart(16, '0'));

export function namespaceRecords(
  groups: [string, DatasetInfo[]][],
  moduleOf?: (namespace: string) => string | null,
): NamespaceRecord[] {
  return groups.map(([name, tables]) => {
    const updated = tables
      .map((t) => t.updated_at)
      .filter((value): value is string => !!value)
      .sort()
      .at(-1);
    return {
      name,
      tables,
      rows: sumKnown(tables.map((t) => t.rows)).total,
      sizeBytes: sumKnown(tables.map((t) => t.size_bytes)).total,
      updatedAt: updated ?? null,
      module: moduleOf?.(name) ?? null,
    };
  });
}

const PROPERTIES: PropertyDef<NamespaceRecord, NamespaceKey>[] = [
  { key: 'name', label: 'Namespace', type: 'title', values: (r) => [r.name] },
  { key: 'tables', label: 'Tables', type: 'multi', values: (r) => r.tables.map((t) => t.name) },
  {
    key: 'count',
    label: 'Table count',
    type: 'text',
    values: (r) => [String(r.tables.length)],
    sortValue: (r) => numberKey(r.tables.length),
  },
  {
    key: 'rows',
    label: 'Rows',
    type: 'text',
    values: (r) => (r.rows === null ? [] : [formatRows(r.rows)]),
    sortValue: (r) => numberKey(r.rows),
  },
  {
    key: 'volume',
    label: 'Volume',
    type: 'text',
    values: (r) => (r.sizeBytes === null ? [] : [formatMo(r.sizeBytes)]),
    sortValue: (r) => numberKey(r.sizeBytes),
  },
  {
    key: 'updated',
    label: 'Updated',
    type: 'date',
    values: (r) => one(r.updatedAt?.slice(0, 10)),
    sortValue: (r) => r.updatedAt ?? '',
  },
  { key: 'module', label: 'Module', type: 'select', values: (r) => one(r.module) },
];

export const NAMESPACES_SCHEMA = createSchema<NamespaceRecord, NamespaceKey>(PROPERTIES);

const VIEW_TYPE_LABELS: Record<NamespaceViewType, string> = { gallery: 'Gallery', table: 'Table', list: 'List' };

const DEFAULT_VISIBLE: Record<NamespaceViewType, NamespaceKey[]> = {
  gallery: ['tables'],
  table: ['count', 'rows', 'volume', 'updated', 'module'],
  list: ['count', 'rows', 'updated'],
};

export const NAMESPACE_VIEWS: DatabaseViewsOptions<NamespaceKey, NamespaceViewType> = {
  storagePrefix: 'nexus.datasets.namespaces.views',
  viewTypeLabels: VIEW_TYPE_LABELS,
  propertyKeys: PROPERTIES.map((p) => p.key),
  titleKey: 'name',
  createView: (type, name) => ({ name, type, visible: [...DEFAULT_VISIBLE[type]], filters: [], sort: null, groupBy: null }),
  defaultViews: () => [NAMESPACE_VIEWS.createView('gallery', 'Gallery'), NAMESPACE_VIEWS.createView('table', 'Table')],
};

const VIEW_TYPES: ViewTypeDef<NamespaceViewType>[] = [
  { type: 'gallery', label: VIEW_TYPE_LABELS.gallery, icon: LayoutGrid },
  { type: 'table', label: VIEW_TYPE_LABELS.table, icon: Table2 },
  { type: 'list', label: VIEW_TYPE_LABELS.list, icon: List },
];

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function namespaceGroups(
  records: NamespaceRecord[],
  view: ViewConfig<NamespaceKey, NamespaceViewType>,
  search: string,
) {
  const { applyFilters, applySearch, applySort, groupRecords } = NAMESPACES_SCHEMA;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters), search), view.sort), view.groupBy);
}

function PropertyText({ record, propertyKey }: { record: NamespaceRecord; propertyKey: NamespaceKey }) {
  const text = NAMESPACES_SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

function NamespaceDatabaseCard({
  record,
  visible,
  badges,
  onOpen,
}: {
  record: NamespaceRecord;
  visible: NamespaceKey[];
  badges?: ReactNode;
  onOpen: () => void;
}) {
  const chips = tableChips(record.tables.map((t) => t.name));
  const facts = visible
    .filter((key) => key !== 'tables')
    .map((key) => ({
      id: key,
      label: NAMESPACES_SCHEMA.propertyByKey[key].label,
      value: <PropertyText record={record} propertyKey={key} />,
    }));
  return (
    <DataCard
      title={record.name}
      titleHint={record.name}
      badges={badges}
      facts={facts}
      data-namespace={record.name}
      aria-label={`Open ${record.name}`}
      role="button"
      tabIndex={0}
      onClick={onOpen}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onOpen();
        }
      }}
    >
      <p className="datasets-card-subtitle">{namespaceSubtitle(record.tables)}</p>
      {visible.includes('tables') ? <TableChips names={chips.names} more={chips.more} /> : null}
    </DataCard>
  );
}

export function NamespacesDatabase({
  workspaceId,
  groups,
  moduleOf,
  badges,
  onOpen,
}: {
  workspaceId: string | null;
  /** The namespaces and their tables, after the sidebar's filters. */
  groups: [string, DatasetInfo[]][];
  moduleOf?: (namespace: string) => string | null;
  badges?: (namespace: string, tables: DatasetInfo[]) => ReactNode;
  onOpen: (namespace: string) => void;
}) {
  const api = useDatabaseViews(workspaceId, NAMESPACE_VIEWS);
  const [search, setSearch] = useState('');
  const records = useMemo(() => namespaceRecords(groups, moduleOf), [groups, moduleOf]);
  const view = api.activeView;
  const shown = useMemo(() => namespaceGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return (
    <div className="datasets-namespaces-db">
      <ViewBar
        api={api}
        schema={NAMESPACES_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={count}
        countLabel={(n) => `${n} ${n === 1 ? 'namespace' : 'namespaces'}`}
        defaultFilterProperty="module"
        groupedTypes={[]}
        defaultGroupBy="module"
        iconOnly
        singleRow
        flush
      />
      {/* No workspace: nothing to read the saved views from, the default ones show at once. */}
      {api.hydrated || !workspaceId ? (
        count === 0 ? (
          <p className="datasets-namespaces-db__empty">No namespace matches this view. Change the search or the filters.</p>
        ) : (
          <DatabaseBody
            schema={NAMESPACES_SCHEMA}
            view={view}
            groups={shown}
            getId={(record) => record.name}
            onOpen={(record) => onOpen(record.name)}
            renderCard={(record, visible) => (
              <NamespaceDatabaseCard
                record={record}
                visible={visible}
                badges={badges?.(record.name, record.tables)}
                onOpen={() => onOpen(record.name)}
              />
            )}
            renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />}
          />
        )
      ) : null}
    </div>
  );
}
