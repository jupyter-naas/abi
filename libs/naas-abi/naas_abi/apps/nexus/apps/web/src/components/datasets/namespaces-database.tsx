'use client';

/**
 * A workspace's namespaces as a database (the Apps pattern, `components/database-view`):
 * gallery, table and list views, a search, filters, a sort, a grouping and the properties
 * shown, saved per workspace. A namespace is one row, its figures read off its tables.
 */
import { Fragment, useMemo, useState, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { LayoutGrid, List, Table2 } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type DatabaseSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { TableChips } from './dataset-cards';
import { namespaceAbout, namespaceIdUnderLabel, sumKnown } from './datasets-model';
import { formatMo, formatRows, namespaceDescription, tableChips, useDatasetsFormat, type DatasetsFormat } from './datasets-format';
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
  /** "Fresh" or "N stale", null when its schedule or last change is unknown. */
  freshness: string | null;
}

export type NamespaceKey =
  | 'name'
  | 'freshness'
  | 'module'
  | 'summary'
  | 'tables'
  | 'count'
  | 'rows'
  | 'volume'
  | 'updated';
export type NamespaceViewType = 'gallery' | 'table' | 'list';

const one = (value: string | null | undefined): string[] => (value ? [value] : []);
/** Numbers sort as numbers: zero-padded, unknown first. */
const numberKey = (value: number | null): string => (value === null ? '' : String(value).padStart(16, '0'));

export function namespaceRecords(
  groups: [string, DatasetInfo[]][],
  moduleOf?: (namespace: string) => string | null,
  freshnessOf?: (namespace: string, tables: DatasetInfo[]) => string | null,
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
      freshness: freshnessOf?.(name, tables) ?? null,
    };
  });
}

export const NAMESPACE_KEYS: NamespaceKey[] = ['name', 'freshness', 'module', 'summary', 'tables', 'count', 'rows', 'volume', 'updated'];

export type NamespacesSchema = DatabaseSchema<NamespaceRecord, NamespaceKey>;

/** The namespaces' properties: `label` names each (the page's language), `text` writes the figures. */
export function namespacesSchema(text: DatasetsFormat, label: (key: NamespaceKey) => string): NamespacesSchema {
  const properties: PropertyDef<NamespaceRecord, NamespaceKey>[] = [
    { key: 'name', label: label('name'), type: 'title', values: (r) => [r.name] },
    { key: 'freshness', label: label('freshness'), type: 'select', values: (r) => one(r.freshness) },
    { key: 'module', label: label('module'), type: 'select', values: (r) => one(r.module) },
    { key: 'summary', label: label('summary'), type: 'text', values: (r) => [namespaceDescription(text, r.tables)] },
    { key: 'tables', label: label('tables'), type: 'multi', values: (r) => r.tables.map((t) => t.name) },
    {
      key: 'count',
      label: label('count'),
      type: 'text',
      values: (r) => [text.format.number(r.tables.length)],
      sortValue: (r) => numberKey(r.tables.length),
    },
    {
      key: 'rows',
      label: label('rows'),
      type: 'text',
      values: (r) => (r.rows === null ? [] : [formatRows(text, r.rows)]),
      sortValue: (r) => numberKey(r.rows),
    },
    {
      key: 'volume',
      label: label('volume'),
      type: 'text',
      values: (r) => (r.sizeBytes === null ? [] : [formatMo(text, r.sizeBytes)]),
      sortValue: (r) => numberKey(r.sizeBytes),
    },
    {
      key: 'updated',
      label: label('updated'),
      type: 'date',
      values: (r) => one(r.updatedAt?.slice(0, 10)),
      sortValue: (r) => r.updatedAt ?? '',
    },
  ];
  return createSchema<NamespaceRecord, NamespaceKey>(properties);
}

/** The namespaces' schema in the page's language. */
export function useNamespacesSchema(): NamespacesSchema {
  const t = useTranslations('datasets.namespaces.columns');
  const text = useDatasetsFormat();
  return useMemo(() => namespacesSchema(text, (key) => t(key)), [t, text]);
}

const DEFAULT_VISIBLE: Record<NamespaceViewType, NamespaceKey[]> = {
  gallery: ['freshness', 'module', 'summary', 'tables'],
  table: ['summary', 'freshness', 'module', 'count', 'rows', 'volume', 'updated'],
  list: ['summary', 'freshness', 'count', 'rows', 'updated'],
};

/** The saved views' options, the view types named by `labels`. */
export function namespaceViews(
  labels: Record<NamespaceViewType, string>,
): DatabaseViewsOptions<NamespaceKey, NamespaceViewType> {
  const options: DatabaseViewsOptions<NamespaceKey, NamespaceViewType> = {
    // v2: Description shows in the Table and List views by default.
    storagePrefix: 'nexus.datasets.namespaces.views.v2',
    viewTypeLabels: labels,
    propertyKeys: NAMESPACE_KEYS,
    titleKey: 'name',
    createView: (type, name) => ({ name, type, visible: [...DEFAULT_VISIBLE[type]], filters: [], sort: null, groupBy: null }),
    defaultViews: () => [options.createView('gallery', labels.gallery), options.createView('table', labels.table)],
  };
  return options;
}

const VIEW_ICONS = { gallery: LayoutGrid, table: Table2, list: List } as const;

/** The saved views' options and the view types, named in the page's language. */
function useNamespaceViews() {
  const t = useTranslations('datasets.namespaces.views');
  return useMemo(() => {
    const labels: Record<NamespaceViewType, string> = { gallery: t('gallery'), table: t('table'), list: t('list') };
    const types: ViewTypeDef<NamespaceViewType>[] = (['gallery', 'table', 'list'] as const).map((type) => ({
      type,
      label: labels[type],
      icon: VIEW_ICONS[type],
    }));
    return { options: namespaceViews(labels), types };
  }, [t]);
}

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function namespaceGroups(
  schema: NamespacesSchema,
  records: NamespaceRecord[],
  view: ViewConfig<NamespaceKey, NamespaceViewType>,
  search: string,
) {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

function PropertyText({ schema, record, propertyKey }: { schema: NamespacesSchema; record: NamespaceRecord; propertyKey: NamespaceKey }) {
  const text = schema.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** How a property shows on a card: a badge, the summary line, the table chips, or a fact. */
const BADGE_KEYS: NamespaceKey[] = ['freshness', 'module'];

function NamespaceDatabaseCard({
  schema,
  record,
  visible,
  renderBadge,
  onOpen,
}: {
  schema: NamespacesSchema;
  record: NamespaceRecord;
  /** The properties the view shows, in its order: the card shows those and the title only. */
  visible: NamespaceKey[];
  renderBadge?: (key: 'freshness' | 'module', record: NamespaceRecord) => ReactNode;
  onOpen: () => void;
}) {
  const t = useTranslations('datasets.cards');
  const format = useDatasetsFormat();
  const chips = tableChips(
    format,
    record.tables.map((table) => table.name),
  );
  const badges = visible
    .filter((key) => BADGE_KEYS.includes(key))
    .map((key) => {
      const badge = renderBadge?.(key as 'freshness' | 'module', record);
      const text = schema.propertyText(record, key);
      if (badge) return <Fragment key={key}>{badge}</Fragment>;
      return text ? (
        <Badge key={key} title={schema.propertyByKey[key].label}>
          {text}
        </Badge>
      ) : null;
    })
    .filter(Boolean);
  const facts = visible
    .filter((key) => !BADGE_KEYS.includes(key) && key !== 'summary' && key !== 'tables')
    .map((key) => ({
      id: key,
      label: schema.propertyByKey[key].label,
      value: <PropertyText schema={schema} record={record} propertyKey={key} />,
    }));
  const body = visible
    .filter((key) => key === 'summary' || key === 'tables')
    .map((key) =>
      key === 'summary' ? (
        <p key={key} className="datasets-card-subtitle">
          {namespaceDescription(format, record.tables)}
        </p>
      ) : (
        <TableChips key={key} names={chips.names} more={chips.more} />
      ),
    );
  return (
    <DataCard
      title={namespaceAbout(record.tables).label ?? record.name}
      titleHint={record.name}
      subtitle={namespaceIdUnderLabel(record.name, record.tables)}
      badges={badges.length > 0 ? badges : undefined}
      facts={facts}
      data-namespace={record.name}
      aria-label={t('open', { name: record.name })}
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
      {body.length > 0 ? body : null}
    </DataCard>
  );
}

export function NamespacesDatabase({
  workspaceId,
  groups,
  moduleOf,
  freshnessOf,
  renderBadge,
  onOpen,
}: {
  workspaceId: string | null;
  /** The namespaces and their tables, after the sidebar's filters. */
  groups: [string, DatasetInfo[]][];
  moduleOf?: (namespace: string) => string | null;
  /** The Freshness property ("Fresh", "N stale"). */
  freshnessOf?: (namespace: string, tables: DatasetInfo[]) => string | null;
  /** A card's Freshness or Module badge (a link, a tooltip); its text when none. */
  renderBadge?: (key: 'freshness' | 'module', record: NamespaceRecord) => ReactNode;
  onOpen: (namespace: string) => void;
}) {
  const t = useTranslations('datasets.namespaces');
  const text = useDatasetsFormat();
  const schema = useNamespacesSchema();
  const { options, types } = useNamespaceViews();
  const api = useDatabaseViews(workspaceId, options);
  const [search, setSearch] = useState('');
  const records = useMemo(
    () => namespaceRecords(groups, moduleOf, freshnessOf),
    [groups, moduleOf, freshnessOf],
  );
  const view = api.activeView;
  const shown = useMemo(() => namespaceGroups(schema, records, view, search), [schema, records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return (
    <div className="datasets-namespaces-db">
      <ViewBar
        api={api}
        schema={schema}
        viewTypes={types}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={count}
        countLabel={(n) => text.t('namespaces', { count: n })}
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
          <p className="datasets-namespaces-db__empty">{t('noMatch')}</p>
        ) : (
          <DatabaseBody
            schema={schema}
            view={view}
            groups={shown}
            facetRecords={records}
            onViewChange={api.updateActiveView}
            getId={(record) => record.name}
            onOpen={(record) => onOpen(record.name)}
            renderCard={(record, visible) => (
              <NamespaceDatabaseCard
                schema={schema}
                record={record}
                visible={visible}
                renderBadge={renderBadge}
                onOpen={() => onOpen(record.name)}
              />
            )}
            renderValue={(record, key) => <PropertyText schema={schema} record={record} propertyKey={key} />}
          />
        )
      ) : null}
    </div>
  );
}
