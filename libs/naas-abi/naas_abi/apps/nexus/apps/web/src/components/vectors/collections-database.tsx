'use client';

/**
 * Vector collections as a database (the Datasets pattern, `namespaces-database.tsx`): gallery,
 * table and list views, a search, filters, a sort, a grouping and the properties shown, saved
 * per workspace. A collection is one row: its embedding model, dimension, distance, vectors and
 * placement. In a workspace, "All models" and "All dimensions" of the sidebar narrow the
 * collections (`include`, the vectors store); Platform Settings has no such filters. The
 * collections record no change date: there is no Updated property.
 */
import { useEffect, useMemo, useState } from 'react';
import { LayoutGrid, List, Table2 } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, translate, useText } from '@/i18n/message';
import { formatter, type Formatter } from '@/i18n/format';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type DatabaseSchema, type Filter, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { formatCount, modelOf, NO_MODEL_CHOICE, placementLabel, type TextOf } from './vectors-model';
import type { VectorCollection } from './vectors-types';
import { VectorsIcon } from './vectors-icon';
import './vectors.css';

export interface CollectionRecord {
  name: string;
  /** Its embedding model; '' when it has none. */
  model: string;
  dimension: number | null;
  distance: string | null;
  vectors: number;
  /** "This workspace", "Platform" (or the page's own words, `placementOf`). */
  placement: string;
  collection: VectorCollection;
}

export type CollectionKey = 'name' | 'model' | 'placement' | 'distance' | 'dimension' | 'vectors';
export type CollectionViewType = 'gallery' | 'table' | 'list';

const one = (value: string | null | undefined): string[] => (value ? [value] : []);
/** Numbers sort as numbers: zero-padded, unknown first. */
const numberKey = (value: number | null): string => (value === null ? '' : String(value).padStart(16, '0'));

export function collectionRecords(
  collections: VectorCollection[],
  placementOf: (collection: VectorCollection) => string,
): CollectionRecord[] {
  return collections.map((collection) => ({
    name: collection.name,
    model: modelOf(collection),
    dimension: collection.dimension,
    distance: collection.distance,
    vectors: collection.vectors,
    placement: placementOf(collection),
    collection,
  }));
}

/** The workspace's words for a collection's placement (`text`: the page's, `useText()`). */
export function workspacePlacement(
  workspaceId: string | null,
  text: TextOf = translate,
): (collection: VectorCollection) => string {
  return (collection) => placementLabel(collection, workspaceId, text);
}

const COLLECTION_KEYS: CollectionKey[] = ['name', 'model', 'placement', 'distance', 'dimension', 'vectors'];

export type CollectionsSchema = DatabaseSchema<CollectionRecord, CollectionKey>;

/** The collections' properties, named in the page's language (`useText()`, `useFormatter()`). */
export function collectionsSchema(text: TextOf = translate, format: Formatter = formatter()): CollectionsSchema {
  const label = (key: CollectionKey) => text(msg(`vectors.collections.columns.${key}`));
  const properties: PropertyDef<CollectionRecord, CollectionKey>[] = [
    { key: 'name', label: label('name'), type: 'title', values: (r) => [r.name] },
    { key: 'model', label: label('model'), type: 'select', values: (r) => one(r.model) },
    { key: 'placement', label: label('placement'), type: 'select', values: (r) => [r.placement] },
    { key: 'distance', label: label('distance'), type: 'select', values: (r) => one(r.distance) },
    {
      key: 'dimension',
      label: label('dimension'),
      type: 'text',
      values: (r) => (r.dimension === null ? [] : [formatCount(r.dimension, format)]),
      sortValue: (r) => numberKey(r.dimension),
    },
    {
      key: 'vectors',
      label: label('vectors'),
      type: 'text',
      values: (r) => [formatCount(r.vectors, format)],
      sortValue: (r) => numberKey(r.vectors),
    },
  ];
  return createSchema<CollectionRecord, CollectionKey>(properties);
}

/** `collectionsSchema` in a component, in the page's language. */
export function useCollectionsSchema(): CollectionsSchema {
  const text = useText();
  const format = useFormatter();
  return useMemo(() => collectionsSchema(text, format), [text, format]);
}

const VIEW_TYPE_ICONS = { gallery: LayoutGrid, table: Table2, list: List } as const;

/** The view types' names: also the default views'. */
function viewTypeLabels(text: TextOf): Record<CollectionViewType, string> {
  return {
    gallery: text(msg('vectors.collections.views.gallery')),
    table: text(msg('vectors.collections.views.table')),
    list: text(msg('vectors.collections.views.list')),
  };
}

const DEFAULT_VISIBLE: Record<CollectionViewType, CollectionKey[]> = {
  gallery: ['model', 'dimension', 'placement', 'distance', 'vectors'],
  table: ['model', 'dimension', 'placement', 'distance', 'vectors'],
  list: ['model', 'dimension', 'vectors'],
};

/** The views' options, the view types named in the page's language (`useText()`). */
export function collectionViews(text: TextOf = translate): DatabaseViewsOptions<CollectionKey, CollectionViewType> {
  const labels = viewTypeLabels(text);
  const createView = (type: CollectionViewType, name: string) => ({
    name,
    type,
    visible: [...DEFAULT_VISIBLE[type]],
    filters: [],
    sort: null,
    groupBy: null,
  });
  return {
    // v2: the Model property (#1748), shown by default.
    storagePrefix: 'nexus.vectors.collections.views.v2',
    viewTypeLabels: labels,
    propertyKeys: COLLECTION_KEYS,
    titleKey: 'name',
    createView,
    defaultViews: () => [
      createView('gallery', labels.gallery),
      createView('table', labels.table),
      createView('list', labels.list),
    ],
  };
}

function viewTypes(text: TextOf): ViewTypeDef<CollectionViewType>[] {
  const labels = viewTypeLabels(text);
  return (['gallery', 'table', 'list'] as const).map((type) => ({ type, label: labels[type], icon: VIEW_TYPE_ICONS[type] }));
}

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function collectionGroups(
  records: CollectionRecord[],
  view: ViewConfig<CollectionKey, CollectionViewType>,
  search: string,
  schema: CollectionsSchema = collectionsSchema(),
) {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
  return groupRecords(
    applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort),
    view.groupBy,
  );
}

function PropertyText({
  schema,
  record,
  propertyKey,
}: {
  schema: CollectionsSchema;
  record: CollectionRecord;
  propertyKey: CollectionKey;
}) {
  const text = schema.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** Shown as badges on a card; the others are facts. */
const BADGE_KEYS: CollectionKey[] = ['model', 'dimension', 'placement', 'distance'];
/** The properties a card shows at most; the others are counted in a "+N" badge. */
export const MAX_CARD_PROPERTIES = 5;

/** A card's properties, in the view's order: the first five shown, the others counted. */
export function cardProperties(visible: CollectionKey[]): { shown: CollectionKey[]; hidden: CollectionKey[] } {
  const properties = visible.filter((key) => key !== 'name');
  return { shown: properties.slice(0, MAX_CARD_PROPERTIES), hidden: properties.slice(MAX_CARD_PROPERTIES) };
}

// -- the filters the bar's dropdowns saved in a view, before they were dropped ---------------

/** The ids of those filters. */
export const MODEL_FILTER_ID = 'quick-model';
export const DIMENSION_FILTER_ID = 'quick-dimension';
/** "No model": the collections without one. */
export { NO_MODEL_CHOICE };

type CollectionFilter = Filter<CollectionKey>;

/** The view's filters without the dropdowns' (views saved while they were in the bar). */
export function withoutQuickFilters(filters: CollectionFilter[]): CollectionFilter[] {
  return filters.filter((filter) => filter.id !== MODEL_FILTER_ID && filter.id !== DIMENSION_FILTER_ID);
}

function CollectionCard({
  schema,
  record,
  visible,
  onOpen,
}: {
  schema: CollectionsSchema;
  record: CollectionRecord;
  /** The properties the view shows, in its order: the card shows those and the title only. */
  visible: CollectionKey[];
  onOpen: () => void;
}) {
  const t = useTranslations('vectors.collections');
  const { shown, hidden } = cardProperties(visible);
  const badges = shown
    .filter((key) => BADGE_KEYS.includes(key))
    .map((key) => {
      const text = schema.propertyText(record, key);
      // The platform's collections are the default: only a workspace's own gets a placement badge.
      if (key === 'placement' && !record.collection.workspace_id) return null;
      return text ? (
        <Badge key={key} title={schema.propertyByKey[key].label}>
          {text}
        </Badge>
      ) : null;
    })
    .filter(Boolean);
  if (hidden.length > 0) {
    badges.push(
      <Badge
        key="more"
        data-more-properties={hidden.length}
        title={hidden.map((key) => schema.propertyByKey[key].label).join(', ')}
      >
        +{hidden.length}
      </Badge>,
    );
  }
  const facts = shown
    .filter((key) => !BADGE_KEYS.includes(key))
    .map((key) => ({
      id: key,
      label: schema.propertyByKey[key].label,
      value: <PropertyText schema={schema} record={record} propertyKey={key} />,
    }));
  return (
    <DataCard
      icon={VectorsIcon}
      title={record.name}
      titleHint={record.name}
      badges={badges.length > 0 ? badges : undefined}
      facts={facts}
      data-collection={record.name}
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
    />
  );
}

export function CollectionsDatabase({
  workspaceId,
  collections,
  placementOf,
  onOpen,
  include,
}: {
  /** Where the views are saved; none shows the default views at once. */
  workspaceId: string | null;
  collections: VectorCollection[];
  placementOf: (collection: VectorCollection) => string;
  onOpen: (collection: VectorCollection) => void;
  /** The collections shown (the sidebar's model and dimension); all when none. */
  include?: (collection: VectorCollection) => boolean;
}) {
  const t = useTranslations('vectors.collections');
  const text = useText();
  const schema = useCollectionsSchema();
  const options = useMemo(() => collectionViews(text), [text]);
  const types = useMemo(() => viewTypes(text), [text]);
  const api = useDatabaseViews(workspaceId, options);
  const [search, setSearch] = useState('');
  const narrowed = useMemo(() => (include ? collections.filter(include) : collections), [collections, include]);
  const records = useMemo(() => collectionRecords(narrowed, placementOf), [narrowed, placementOf]);
  const view = api.activeView;
  const { updateActiveView } = api;
  // A view saved with the old bar's dropdowns would narrow with nothing to undo it.
  const staleQuick = withoutQuickFilters(view.filters).length !== view.filters.length;
  useEffect(() => {
    if (staleQuick) updateActiveView({ filters: withoutQuickFilters(view.filters) });
  }, [staleQuick, updateActiveView, view.filters]);
  const shown = useMemo(() => collectionGroups(records, view, search, schema), [records, view, search, schema]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return (
    <div className="vectors-collections-db">
      <ViewBar
        api={api}
        schema={schema}
        viewTypes={types}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={count}
        countLabel={(n) => t('count', { count: n })}
        defaultFilterProperty="placement"
        groupedTypes={[]}
        defaultGroupBy="placement"
        iconOnly
        singleRow
        flush
      />
      {api.hydrated || !workspaceId ? (
        count === 0 ? (
          <p className="vectors-collections-db__empty">{t('noMatch')}</p>
        ) : (
          <DatabaseBody
            schema={schema}
            view={view}
            groups={shown}
            facetRecords={records}
            onViewChange={api.updateActiveView}
            getId={(record) => record.name}
            onOpen={(record) => onOpen(record.collection)}
            renderCard={(record, visible) => (
              <CollectionCard schema={schema} record={record} visible={visible} onOpen={() => onOpen(record.collection)} />
            )}
            renderValue={(record, key) => <PropertyText schema={schema} record={record} propertyKey={key} />}
          />
        )
      ) : null}
    </div>
  );
}
