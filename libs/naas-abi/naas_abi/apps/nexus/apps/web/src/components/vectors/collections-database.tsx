'use client';

/**
 * Vector collections as a database (the Datasets pattern, `namespaces-database.tsx`): gallery,
 * table and list views, a search, filters, a sort, a grouping and the properties shown, saved
 * per workspace. A collection is one row: its dimension, distance, vectors and placement. The
 * collections record no change date: there is no Updated property.
 */
import { useMemo, useState } from 'react';
import { LayoutGrid, List, Table2 } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import { formatCount, placementLabel } from './vectors-model';
import type { VectorCollection } from './vectors-types';
import { VectorsIcon } from './vectors-icon';
import './vectors.css';

export interface CollectionRecord {
  name: string;
  dimension: number | null;
  distance: string | null;
  vectors: number;
  /** "This workspace", "Platform" (or the page's own words, `placementOf`). */
  placement: string;
  collection: VectorCollection;
}

export type CollectionKey = 'name' | 'placement' | 'distance' | 'dimension' | 'vectors';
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
  gallery: ['placement', 'distance', 'dimension', 'vectors'],
  table: ['placement', 'distance', 'dimension', 'vectors'],
  list: ['placement', 'dimension', 'vectors'],
};

export const COLLECTION_VIEWS: DatabaseViewsOptions<CollectionKey, CollectionViewType> = {
  storagePrefix: 'nexus.vectors.collections.views.v1',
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
const BADGE_KEYS: CollectionKey[] = ['placement', 'distance'];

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
  const badges = visible
    .filter((key) => BADGE_KEYS.includes(key))
    .map((key) => {
      const text = COLLECTIONS_SCHEMA.propertyText(record, key);
      return text ? (
        <Badge key={key} title={COLLECTIONS_SCHEMA.propertyByKey[key].label}>
          {text}
        </Badge>
      ) : null;
    })
    .filter(Boolean);
  const facts = visible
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
}: {
  /** Where the views are saved; none shows the default views at once. */
  workspaceId: string | null;
  collections: VectorCollection[];
  placementOf: (collection: VectorCollection) => string;
  onOpen: (collection: VectorCollection) => void;
}) {
  const api = useDatabaseViews(workspaceId, COLLECTION_VIEWS);
  const [search, setSearch] = useState('');
  const records = useMemo(() => collectionRecords(collections, placementOf), [collections, placementOf]);
  const view = api.activeView;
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
