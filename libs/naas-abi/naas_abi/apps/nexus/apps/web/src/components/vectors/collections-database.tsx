'use client';

/**
 * Vector collections as a database (the Datasets pattern, `namespaces-database.tsx`): gallery,
 * table and list views, a search, filters, a sort, a grouping and the properties shown, saved
 * per workspace. A collection is one row: its embedding model, dimension, distance, vectors and
 * placement. "All models" and "All dimensions" narrow the collections: in a workspace they are
 * the sidebar's (`include`, the vectors store); where there is no Vectors sidebar (Platform
 * Settings) they are two dropdowns of the bar (`barFilters`), filters of the view. The
 * collections record no change date: there is no Updated property.
 */
import { useEffect, useMemo, useState } from 'react';
import { LayoutGrid, List, Table2 } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type Filter, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { MenuSelect } from '@/components/database-view/primitives';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { formatCount, modelOf, NO_MODEL, NO_MODEL_CHOICE, PLATFORM_PLACEMENT, placementLabel } from './vectors-model';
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

/** The workspace's words for a collection's placement. */
export function workspacePlacement(workspaceId: string | null): (collection: VectorCollection) => string {
  return (collection) => placementLabel(collection, workspaceId);
}

const PROPERTIES: PropertyDef<CollectionRecord, CollectionKey>[] = [
  { key: 'name', label: 'Collection', type: 'title', values: (r) => [r.name] },
  { key: 'model', label: 'Model', type: 'select', values: (r) => one(r.model) },
  { key: 'placement', label: 'Placement', type: 'select', values: (r) => [r.placement] },
  { key: 'distance', label: 'Distance', type: 'select', values: (r) => one(r.distance) },
  {
    key: 'dimension',
    label: 'Dimension',
    type: 'text',
    values: (r) => (r.dimension === null ? [] : [formatCount(r.dimension)]),
    sortValue: (r) => numberKey(r.dimension),
  },
  {
    key: 'vectors',
    label: 'Vectors',
    type: 'text',
    values: (r) => [formatCount(r.vectors)],
    sortValue: (r) => numberKey(r.vectors),
  },
];

export const COLLECTIONS_SCHEMA = createSchema<CollectionRecord, CollectionKey>(PROPERTIES);

const VIEW_TYPE_LABELS: Record<CollectionViewType, string> = { gallery: 'Gallery', table: 'Table', list: 'List' };

const DEFAULT_VISIBLE: Record<CollectionViewType, CollectionKey[]> = {
  gallery: ['model', 'dimension', 'placement', 'distance', 'vectors'],
  table: ['model', 'dimension', 'placement', 'distance', 'vectors'],
  list: ['model', 'dimension', 'vectors'],
};

export const COLLECTION_VIEWS: DatabaseViewsOptions<CollectionKey, CollectionViewType> = {
  // v2: the Model property (#1748), shown by default.
  storagePrefix: 'nexus.vectors.collections.views.v2',
  viewTypeLabels: VIEW_TYPE_LABELS,
  propertyKeys: PROPERTIES.map((p) => p.key),
  titleKey: 'name',
  createView: (type, name) => ({ name, type, visible: [...DEFAULT_VISIBLE[type]], filters: [], sort: null, groupBy: null }),
  defaultViews: () => [
    COLLECTION_VIEWS.createView('gallery', 'Gallery'),
    COLLECTION_VIEWS.createView('table', 'Table'),
    COLLECTION_VIEWS.createView('list', 'List'),
  ],
};

const VIEW_TYPES: ViewTypeDef<CollectionViewType>[] = [
  { type: 'gallery', label: VIEW_TYPE_LABELS.gallery, icon: LayoutGrid },
  { type: 'table', label: VIEW_TYPE_LABELS.table, icon: Table2 },
  { type: 'list', label: VIEW_TYPE_LABELS.list, icon: List },
];

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function collectionGroups(
  records: CollectionRecord[],
  view: ViewConfig<CollectionKey, CollectionViewType>,
  search: string,
) {
  const { applyFilters, applySearch, applySort, groupRecords } = COLLECTIONS_SCHEMA;
  return groupRecords(
    applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort),
    view.groupBy,
  );
}

function PropertyText({ record, propertyKey }: { record: CollectionRecord; propertyKey: CollectionKey }) {
  const text = COLLECTIONS_SCHEMA.propertyText(record, propertyKey);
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

// -- the bar's two dropdowns: filters of the view --------------------------------------------

/** The dropdowns' filters, by a fixed id: one each, replaced as the choice changes. */
export const MODEL_FILTER_ID = 'quick-model';
export const DIMENSION_FILTER_ID = 'quick-dimension';
/** "No model": the collections without one. */
export { NO_MODEL_CHOICE };

type CollectionFilter = Filter<CollectionKey>;

/** The view's filters with the dropdown's choice ('' for all: its filter dropped). */
export function withQuickFilter(
  filters: CollectionFilter[],
  id: typeof MODEL_FILTER_ID | typeof DIMENSION_FILTER_ID,
  choice: string,
): CollectionFilter[] {
  const others = filters.filter((filter) => filter.id !== id);
  if (!choice) return others;
  const property: CollectionKey = id === MODEL_FILTER_ID ? 'model' : 'dimension';
  if (choice === NO_MODEL_CHOICE) return [...others, { id, property, operator: 'is_empty', value: '' }];
  return [...others, { id, property, operator: 'is', value: choice }];
}

/** The view's filters without the dropdowns' (a workspace's views saved before they moved to the sidebar). */
export function withoutQuickFilters(filters: CollectionFilter[]): CollectionFilter[] {
  return filters.filter((filter) => filter.id !== MODEL_FILTER_ID && filter.id !== DIMENSION_FILTER_ID);
}

/** The dropdown's choice the view's filters hold ('' for all). */
export function quickChoice(filters: CollectionFilter[], id: string): string {
  const filter = filters.find((f) => f.id === id);
  if (!filter) return '';
  return filter.operator === 'is_empty' ? NO_MODEL_CHOICE : filter.value;
}

/** The dropdowns' options: the models A to Z (then "No model" when some have none), the dimensions in order. */
export function quickOptions(records: CollectionRecord[]): { models: string[]; noModel: boolean; dimensions: string[] } {
  const models = [...new Set(records.map((r) => r.model).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  const sizes = [...new Set(records.map((r) => r.dimension).filter((d): d is number => d !== null))].sort((a, b) => a - b);
  return { models, noModel: records.some((r) => !r.model), dimensions: sizes.map((d) => formatCount(d)) };
}

function QuickFilters({
  records,
  view,
  onChange,
}: {
  records: CollectionRecord[];
  view: ViewConfig<CollectionKey, CollectionViewType>;
  onChange: (filters: CollectionFilter[]) => void;
}) {
  const options = useMemo(() => quickOptions(records), [records]);
  return (
    <>
      <MenuSelect
        value={quickChoice(view.filters, MODEL_FILTER_ID)}
        onChange={(choice) => onChange(withQuickFilter(view.filters, MODEL_FILTER_ID, choice))}
        className="w-36"
      >
        <option value="">All models</option>
        {options.models.map((model) => (
          <option key={model} value={model}>
            {model}
          </option>
        ))}
        {options.noModel ? <option value={NO_MODEL_CHOICE}>{NO_MODEL}</option> : null}
      </MenuSelect>
      <MenuSelect
        value={quickChoice(view.filters, DIMENSION_FILTER_ID)}
        onChange={(choice) => onChange(withQuickFilter(view.filters, DIMENSION_FILTER_ID, choice))}
        className="w-32"
      >
        <option value="">All dimensions</option>
        {options.dimensions.map((dimension) => (
          <option key={dimension} value={dimension}>
            {dimension}
          </option>
        ))}
      </MenuSelect>
    </>
  );
}

function CollectionCard({
  record,
  visible,
  onOpen,
}: {
  record: CollectionRecord;
  /** The properties the view shows, in its order: the card shows those and the title only. */
  visible: CollectionKey[];
  onOpen: () => void;
}) {
  const { shown, hidden } = cardProperties(visible);
  const badges = shown
    .filter((key) => BADGE_KEYS.includes(key))
    .map((key) => {
      const text = COLLECTIONS_SCHEMA.propertyText(record, key);
      // The platform's collections are the default: only a workspace's own gets a placement badge.
      if (key === 'placement' && text === PLATFORM_PLACEMENT) return null;
      return text ? (
        <Badge key={key} title={COLLECTIONS_SCHEMA.propertyByKey[key].label}>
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
        title={hidden.map((key) => COLLECTIONS_SCHEMA.propertyByKey[key].label).join(', ')}
      >
        +{hidden.length}
      </Badge>,
    );
  }
  const facts = shown
    .filter((key) => !BADGE_KEYS.includes(key))
    .map((key) => ({
      id: key,
      label: COLLECTIONS_SCHEMA.propertyByKey[key].label,
      value: <PropertyText record={record} propertyKey={key} />,
    }));
  return (
    <DataCard
      icon={VectorsIcon}
      title={record.name}
      titleHint={record.name}
      badges={badges.length > 0 ? badges : undefined}
      facts={facts}
      data-collection={record.name}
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
    />
  );
}

export function CollectionsDatabase({
  workspaceId,
  collections,
  placementOf,
  onOpen,
  barFilters = false,
  include,
}: {
  /** Where the views are saved; none shows the default views at once. */
  workspaceId: string | null;
  collections: VectorCollection[];
  placementOf: (collection: VectorCollection) => string;
  onOpen: (collection: VectorCollection) => void;
  /** "All models" and "All dimensions" as dropdowns of the bar: where no sidebar holds them. */
  barFilters?: boolean;
  /** The collections shown (the sidebar's model and dimension); all when none. */
  include?: (collection: VectorCollection) => boolean;
}) {
  const api = useDatabaseViews(workspaceId, COLLECTION_VIEWS);
  const [search, setSearch] = useState('');
  const narrowed = useMemo(() => (include ? collections.filter(include) : collections), [collections, include]);
  const records = useMemo(() => collectionRecords(narrowed, placementOf), [narrowed, placementOf]);
  const view = api.activeView;
  const { updateActiveView } = api;
  // Without the bar's dropdowns, a view saved with their filters would narrow with nothing to undo it.
  const staleQuick = !barFilters && withoutQuickFilters(view.filters).length !== view.filters.length;
  useEffect(() => {
    if (staleQuick) updateActiveView({ filters: withoutQuickFilters(view.filters) });
  }, [staleQuick, updateActiveView, view.filters]);
  const shown = useMemo(() => collectionGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);

  return (
    <div className="vectors-collections-db">
      <ViewBar
        api={api}
        schema={COLLECTIONS_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={count}
        countLabel={(n) => `${n} ${n === 1 ? 'collection' : 'collections'}`}
        defaultFilterProperty="placement"
        groupedTypes={[]}
        defaultGroupBy="placement"
        iconOnly
        singleRow
        flush
        actions={
          barFilters ? (
            <QuickFilters records={records} view={view} onChange={(filters) => api.updateActiveView({ filters })} />
          ) : undefined
        }
      />
      {api.hydrated || !workspaceId ? (
        count === 0 ? (
          <p className="vectors-collections-db__empty">No collection matches this view. Change the search or the filters.</p>
        ) : (
          <DatabaseBody
            schema={COLLECTIONS_SCHEMA}
            view={view}
            groups={shown}
            facetRecords={records}
            onViewChange={api.updateActiveView}
            getId={(record) => record.name}
            onOpen={(record) => onOpen(record.collection)}
            renderCard={(record, visible) => (
              <CollectionCard record={record} visible={visible} onOpen={() => onOpen(record.collection)} />
            )}
            renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />}
          />
        )
      ) : null}
    </div>
  );
}
