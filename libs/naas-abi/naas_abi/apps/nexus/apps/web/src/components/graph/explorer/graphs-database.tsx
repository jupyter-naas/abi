'use client';

/**
 * The named graphs as a database (the Datasets pattern, `components/database-view`):
 * gallery, table and list views, a search, filters, a sort, a grouping and the properties
 * shown, saved per workspace. The gallery keeps the graph tiles, grouped by role.
 */
import { useMemo, useState, type CSSProperties } from 'react';
import { LayoutGrid, List, Table2 } from 'lucide-react';
import { createSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import type { ExplorerGraphMetrics, KnowledgeGraphTarget } from '@/lib/graph-explorer';
import './graph-explorer.css';

export interface GraphRecord {
  uri: string;
  label: string;
  role: string;
  /** Null while the graph is counted, or when the store could not count it. */
  triples: number | null;
  instances: number | null;
  /** The owner workspace's name ("This workspace" for the caller's), null when placed nowhere. */
  owner: string | null;
  /** What the caller may do with the graph; null on the platform (its administrators read). */
  access: 'Read and write' | 'Read only' | null;
  /** The catalog's last change (ISO), null when it records none. */
  updatedAt: string | null;
  pending: boolean;
  /** Metrics the store could not read for this graph. */
  unavailable: string[];
}

export type GraphKey = 'name' | 'role' | 'iri' | 'triples' | 'instances' | 'owner' | 'access' | 'updated';
export type GraphViewType = 'gallery' | 'table' | 'list';

export const THIS_WORKSPACE = 'This workspace';

export function graphRecords(metrics: ExplorerGraphMetrics[], target: KnowledgeGraphTarget): GraphRecord[] {
  return metrics.map((graph) => {
    const ownerId = graph.owner_workspace_id ?? null;
    const owner =
      ownerId === null
        ? null
        : target.scope === 'workspace' && ownerId === target.workspaceId
          ? THIS_WORKSPACE
          : graph.owner_workspace_name || 'Another workspace';
    return {
      uri: graph.uri,
      label: graph.label,
      role: graph.role_label || 'unknown',
      triples: graph.pending ? null : graph.triples ?? null,
      instances: graph.pending ? null : graph.instances ?? null,
      owner,
      access: target.scope === 'platform' ? null : graph.can_write ? 'Read and write' : 'Read only',
      updatedAt: graph.updated_at ?? null,
      pending: !!graph.pending,
      unavailable: graph.unavailable ?? [],
    };
  });
}

export const formatCount = (value: number | null | undefined) => (value == null ? '—' : value.toLocaleString());
export const graphsBadge = (count: number) => `${count.toLocaleString()} ${count === 1 ? 'graph' : 'graphs'}`;

const one = (value: string | null | undefined): string[] => (value ? [value] : []);
/** Numbers sort as numbers: zero-padded; an unknown one is blank, and blanks sort last. */
const numberKey = (value: number | null): string => (value === null ? '' : String(value).padStart(16, '0'));

const PROPERTIES: PropertyDef<GraphRecord, GraphKey>[] = [
  { key: 'name', label: 'Graph', type: 'title', values: (r) => [r.label] },
  { key: 'role', label: 'Role', type: 'select', values: (r) => [r.role] },
  { key: 'iri', label: 'IRI', type: 'text', values: (r) => [r.uri] },
  {
    key: 'triples',
    label: 'Triples',
    type: 'text',
    values: (r) => (r.triples === null ? [] : [r.triples.toLocaleString()]),
    sortValue: (r) => numberKey(r.triples),
  },
  {
    key: 'instances',
    label: 'Instances',
    type: 'text',
    values: (r) => (r.instances === null ? [] : [r.instances.toLocaleString()]),
    sortValue: (r) => numberKey(r.instances),
  },
  { key: 'owner', label: 'Owner workspace', type: 'select', values: (r) => one(r.owner) },
  { key: 'access', label: 'Access', type: 'select', values: (r) => one(r.access) },
  {
    key: 'updated',
    label: 'Updated',
    type: 'date',
    values: (r) => one(r.updatedAt?.slice(0, 10)),
    sortValue: (r) => r.updatedAt ?? '',
  },
];

export const GRAPHS_SCHEMA = createSchema<GraphRecord, GraphKey>(PROPERTIES);

const VIEW_TYPE_LABELS: Record<GraphViewType, string> = { gallery: 'Gallery', table: 'Table', list: 'List' };

const DEFAULT_VISIBLE: Record<GraphViewType, GraphKey[]> = {
  // The tiles of before: the instances, then the triples.
  gallery: ['instances', 'triples'],
  table: ['role', 'triples', 'instances', 'owner', 'access', 'updated'],
  list: ['role', 'triples', 'instances', 'updated'],
};

/** The views of a scope. The platform shows no access: its administrators read every graph. */
export function graphViews(scope: KnowledgeGraphTarget['scope']): DatabaseViewsOptions<GraphKey, GraphViewType> {
  const visible = (type: GraphViewType) =>
    DEFAULT_VISIBLE[type].filter((key) => scope === 'workspace' || key !== 'access');
  const options: DatabaseViewsOptions<GraphKey, GraphViewType> = {
    storagePrefix: 'nexus.graph.graphs.views.v1',
    viewTypeLabels: VIEW_TYPE_LABELS,
    propertyKeys: PROPERTIES.map((p) => p.key),
    titleKey: 'name',
    createView: (type, name) => ({
      name,
      type,
      visible: visible(type),
      filters: [],
      sort: null,
      groupBy: type === 'gallery' ? 'role' : null,
    }),
    defaultViews: () => [options.createView('gallery', 'Gallery'), options.createView('table', 'Table')],
  };
  return options;
}

const VIEW_TYPES: ViewTypeDef<GraphViewType>[] = [
  { type: 'gallery', label: VIEW_TYPE_LABELS.gallery, icon: LayoutGrid },
  { type: 'table', label: VIEW_TYPE_LABELS.table, icon: Table2 },
  { type: 'list', label: VIEW_TYPE_LABELS.list, icon: List },
];

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function graphGroups(records: GraphRecord[], view: ViewConfig<GraphKey, GraphViewType>, search: string) {
  const { applyFilters, applySearch, applySort, groupRecords } = GRAPHS_SCHEMA;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

const PALETTE = ['#3b82f6', '#0891b2', '#8b5cf6', '#d97706', '#16a34a', '#db2777'];

/** Two letters of the graph's name, as the tiles show it. */
export function graphSymbol(label: string): string {
  return (
    label
      .split(/[^\p{L}\p{N}]+/u)
      .filter(Boolean)
      .slice(0, 2)
      .map((word) => word[0])
      .join('')
      .toUpperCase() || 'G'
  );
}

function PropertyText({ record, propertyKey }: { record: GraphRecord; propertyKey: GraphKey }) {
  const text = GRAPHS_SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** A tile's line for a property: "90 instances", "1,200 triples", or the label and value. */
function tileLine(record: GraphRecord, key: GraphKey): string {
  if (key === 'instances') return `${formatCount(record.instances)} instances`;
  if (key === 'triples') return `${formatCount(record.triples)} triples`;
  const text = GRAPHS_SCHEMA.propertyText(record, key);
  return `${GRAPHS_SCHEMA.propertyByKey[key].label}: ${text || '—'}`;
}

/** The graph tile of the gallery (the Knowledge graph's cards since the Explorer). */
export function GraphTile({
  record,
  index,
  color,
  visible,
  onOpen,
}: {
  record: GraphRecord;
  /** Its place in its role (01, 02, …). */
  index: number;
  color: string;
  visible: GraphKey[];
  onOpen: () => void;
}) {
  const figures = visible.filter((key) => key === 'instances' || key === 'triples');
  const others = visible.filter((key) => key !== 'instances' && key !== 'triples');
  return (
    <button
      type="button"
      className="graph-tile"
      title={record.uri}
      aria-label={`Open ${record.label}`}
      data-graph={record.uri}
      style={{ '--tile-color': color } as CSSProperties}
      onClick={onOpen}
    >
      <span className="graph-tile-index">
        <span>{String(index + 1).padStart(2, '0')}</span>
        <span>Graph</span>
      </span>
      <span className="graph-tile-symbol">{graphSymbol(record.label)}</span>
      <strong>{record.label}</strong>
      {record.pending && figures.length > 0 ? (
        <span className="graph-tile-meta">
          <span>Computing…</span>
        </span>
      ) : (
        figures.map((key) => (
          <span className="graph-tile-meta" key={key}>
            <span>{tileLine(record, key)}</span>
          </span>
        ))
      )}
      {others.map((key) => (
        <span className="graph-tile-meta" key={key}>
          <span>{tileLine(record, key)}</span>
        </span>
      ))}
      {record.unavailable.length > 0 ? (
        <span className="graph-tile-meta" title={`Unavailable: ${record.unavailable.join(', ')}`}>
          <span>Incomplete metrics</span>
        </span>
      ) : null}
    </button>
  );
}

export function GraphsDatabase({
  target,
  workspaceId,
  records,
  onOpen,
}: {
  target: KnowledgeGraphTarget;
  /** A workspace's views are saved for it; without one the default views show. */
  workspaceId: string | null;
  /** The graphs, after the sidebar's filters. */
  records: GraphRecord[];
  onOpen: (uri: string) => void;
}) {
  const options = useMemo(() => graphViews(target.scope), [target.scope]);
  const api = useDatabaseViews(workspaceId, options);
  const [search, setSearch] = useState('');
  const view = api.activeView;
  const shown = useMemo(() => graphGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);
  // Colours by role, as the tiles had them; numbers by place in the role.
  const colors = useMemo(() => {
    const roles = [...new Set(records.map((r) => r.role))].sort();
    return new Map(roles.map((role, i) => [role, PALETTE[i % PALETTE.length]]));
  }, [records]);
  const places = useMemo(() => {
    const seen = new Map<string, number>();
    const place = new Map<string, number>();
    for (const record of shown.flatMap((group) => group.records)) {
      const n = seen.get(record.role) ?? 0;
      place.set(record.uri, n);
      seen.set(record.role, n + 1);
    }
    return place;
  }, [shown]);

  return (
    <div className="graph-database">
      <ViewBar
        api={api}
        schema={GRAPHS_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={setSearch}
        count={count}
        countLabel={graphsBadge}
        defaultFilterProperty="role"
        groupedTypes={[]}
        defaultGroupBy="role"
        iconOnly
        singleRow
        flush
      />
      {api.hydrated || !workspaceId ? (
        count === 0 ? (
          <p className="graph-database-empty">No graph matches this view. Change the search or the filters.</p>
        ) : (
          <DatabaseBody
            schema={GRAPHS_SCHEMA}
            view={view}
            groups={shown}
            facetRecords={records}
            onViewChange={api.updateActiveView}
            getId={(record) => record.uri}
            onOpen={(record) => onOpen(record.uri)}
            renderCard={(record, visible) => (
              <GraphTile
                record={record}
                index={places.get(record.uri) ?? 0}
                color={colors.get(record.role) ?? PALETTE[0]}
                visible={visible}
                onOpen={() => onOpen(record.uri)}
              />
            )}
            renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />}
          />
        )
      ) : null}
    </div>
  );
}
