'use client';

/**
 * The named graphs as a database (the Datasets pattern, `components/database-view`):
 * Gallery and Table views, a search, filters, a sort, a grouping and the properties
 * shown, saved per workspace. Gallery shows the platform's data cards (`DataCard`,
 * as Vectors and Datasets).
 */
import { useMemo, useState, type ReactNode } from 'react';
import { LayoutGrid, Table2, type LucideIcon } from 'lucide-react';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import type { ExplorerGraphMetrics, KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { GraphLogoMark, graphLogoSrc } from './graph-logo';
import './graph-explorer.css';

export interface GraphRecord {
  uri: string;
  label: string;
  role: string;
  /** Null while the graph is counted, or when the store could not count it. */
  triples: number | null;
  instances: number | null;
  /** Distinct rdf:type classes, excluding owl:NamedIndividual. */
  classes: number | null;
  /** The owner workspace's name ("This workspace" for the caller's), null when placed nowhere. */
  owner: string | null;
  /** What the caller may do with the graph; null on the platform (its administrators read). */
  access: 'Read and write' | 'Read only' | null;
  /** The catalog's last change (ISO), null when it records none. */
  updatedAt: string | null;
  /** What the graph holds, as typed when it was created or edited. */
  description: string | null;
  pending: boolean;
  /** Metrics the store could not read for this graph. */
  unavailable: string[];
  /** Its logo: a URL, or a path in the storage (`graph-logo.tsx`). */
  logo: string | null;
  logoPath: string | null;
  /** The logo URL as the browser loads it. */
  logoSrc: string | null;
}

export type GraphKey = 'name' | 'description' | 'role' | 'iri' | 'triples' | 'instances' | 'classes' | 'owner' | 'access' | 'updated';
export type GraphViewType = 'gallery' | 'table';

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
      instances: graph.pending ? null : graph.named_individuals ?? null,
      classes: graph.pending ? null : graph.classes ?? null,
      owner,
      access: target.scope === 'platform' ? null : graph.can_write ? 'Read and write' : 'Read only',
      updatedAt: graph.updated_at ?? null,
      description: graph.description?.trim() || null,
      pending: !!graph.pending,
      unavailable: graph.unavailable ?? [],
      logo: graph.logo ?? null,
      logoPath: graph.logo_path ?? null,
      logoSrc: graph.logo_src ?? graph.logo ?? null,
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
  { key: 'description', label: 'Description', type: 'text', values: (r) => one(r.description) },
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
  {
    key: 'classes',
    label: 'Classes',
    type: 'text',
    values: (r) => (r.classes === null ? [] : [r.classes.toLocaleString()]),
    sortValue: (r) => numberKey(r.classes),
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

const VIEW_TYPE_LABELS: Record<GraphViewType, string> = { gallery: 'Gallery', table: 'Table' };
/** The default views' names: the table lists the graphs (the Instances tab lists their instances). */
const DEFAULT_VIEW_NAMES: Record<GraphViewType, string> = { gallery: 'Gallery', table: 'Graphs' };

const DEFAULT_VISIBLE: Record<GraphViewType, GraphKey[]> = {
  // A card: the role and access as badges, then triples, individuals and classes.
  gallery: ['role', 'access', 'triples', 'instances', 'classes'],
  table: ['role', 'triples', 'instances', 'classes', 'owner', 'access', 'updated'],
};

/** The properties a card shows as badges; the others are its facts. */
const BADGE_KEYS: GraphKey[] = ['role', 'access', 'owner'];

/** The views of a scope. The platform shows no access: its administrators read every graph. */
export function graphViews(scope: KnowledgeGraphTarget['scope']): DatabaseViewsOptions<GraphKey, GraphViewType> {
  const visible = (type: GraphViewType) =>
    DEFAULT_VISIBLE[type].filter((key) => scope === 'workspace' || key !== 'access');
  const options: DatabaseViewsOptions<GraphKey, GraphViewType> = {
    // v3 dropped Board; v4 names the table "Graphs". Views saved before are not read back.
    storagePrefix: 'nexus.graph.graphs.views.v4',
    viewTypeLabels: VIEW_TYPE_LABELS,
    propertyKeys: PROPERTIES.map((p) => p.key),
    titleKey: 'name',
    createView: (type, name) => ({
      name,
      type,
      visible: visible(type),
      filters: [],
      sort: null,
      groupBy: null,
    }),
    defaultViews: () => (['gallery', 'table'] as const).map((type) => options.createView(type, DEFAULT_VIEW_NAMES[type])),
  };
  return options;
}

const VIEW_TYPES: ViewTypeDef<GraphViewType>[] = [
  { type: 'gallery', label: VIEW_TYPE_LABELS.gallery, icon: LayoutGrid },
  { type: 'table', label: VIEW_TYPE_LABELS.table, icon: Table2 },
];

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function graphGroups(records: GraphRecord[], view: ViewConfig<GraphKey, GraphViewType>, search: string) {
  const { applyFilters, applySearch, applySort, groupRecords } = GRAPHS_SCHEMA;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

function PropertyText({ record, propertyKey }: { record: GraphRecord; propertyKey: GraphKey }) {
  const text = GRAPHS_SCHEMA.propertyText(record, propertyKey);
  return <span className={text ? undefined : 'text-muted-foreground'}>{text || '—'}</span>;
}

/** A card's figure: "Counting…" while the graph is counted. */
function figure(record: GraphRecord, key: GraphKey) {
  if (record.pending && (key === 'instances' || key === 'triples' || key === 'classes')) return <span className="text-muted-foreground">Counting…</span>;
  return <PropertyText record={record} propertyKey={key} />;
}

/** A graph as the platform's data card (`DataCard`, as a vector collection or a namespace):
 *  the view's badge properties under the title, its other properties as facts. */
export function GraphCard({
  record,
  visible,
  onOpen,
  workspaceId = null,
}: {
  record: GraphRecord;
  /** The workspace whose graph serves a storage path's logo. */
  workspaceId?: string | null;
  /** The properties the view shows, in its order. */
  visible: GraphKey[];
  onOpen: () => void;
}) {
  const badges = visible
    .filter((key) => BADGE_KEYS.includes(key))
    .map((key) => {
      const text = GRAPHS_SCHEMA.propertyText(record, key);
      // A graph without a role says nothing about it on its card.
      if (key === 'role' && record.role === 'unknown') return null;
      return text ? (
        <Badge key={key} variant={key === 'access' && record.access === 'Read and write' ? 'primary' : 'neutral'} title={GRAPHS_SCHEMA.propertyByKey[key].label}>
          {text}
        </Badge>
      ) : null;
    })
    .filter(Boolean);
  if (record.unavailable.length > 0) {
    badges.push(
      <Badge key="unavailable" variant="warning" title={`Unavailable: ${record.unavailable.join(', ')}`}>
        Incomplete metrics
      </Badge>,
    );
  }
  const facts = visible
    .filter((key) => !BADGE_KEYS.includes(key) && key !== 'name' && key !== 'description')
    .map((key) => ({ id: key, label: GRAPHS_SCHEMA.propertyByKey[key].label, value: figure(record, key) }));
  return (
    <DataCard
      iconNode={<GraphLogoMark src={graphLogoSrc(workspaceId, record.uri, record.logoSrc, record.logoPath)} label={record.label} size={20} />}
      title={record.label}
      titleHint={record.uri}
      badges={badges.length > 0 ? badges : undefined}
      summary={record.description ?? undefined}
      facts={facts}
      data-graph={record.uri}
      data-graph-logo={record.logo ? 'url' : record.logoPath ? 'path' : 'none'}
      aria-label={`Open ${record.label}`}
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

/** A tab among the views that is not a saved view (Knowledge, Instances): the page fills it. */
export interface GraphsPageTab {
  id: string;
  label: string;
  icon: LucideIcon;
  /** After the first view (Gallery) or the last (Graphs). */
  at: 'first' | 'last';
  active: boolean;
  onSelect: () => void;
  onLeave: () => void;
  /** What the tab shows under the bar. */
  content: ReactNode;
  /** The bar's tools on the tab (Export). */
  actions?: ReactNode;
}

export function GraphsDatabase({
  target,
  workspaceId,
  records,
  onOpen,
  tabs = [],
}: {
  target: KnowledgeGraphTarget;
  /** A workspace's views are saved for it; without one the default views show. */
  workspaceId: string | null;
  /** The graphs, after the sidebar's filters. */
  records: GraphRecord[];
  onOpen: (uri: string) => void;
  tabs?: GraphsPageTab[];
}) {
  const options = useMemo(() => graphViews(target.scope), [target.scope]);
  const api = useDatabaseViews(workspaceId, options);
  const [search, setSearch] = useState('');
  const view = api.activeView;
  const shown = useMemo(() => graphGroups(records, view, search), [records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);
  const pageTab = tabs.find((tab) => tab.active);

  return (
    <div className="graph-database">
      <ViewBar
        api={api}
        schema={GRAPHS_SCHEMA}
        viewTypes={VIEW_TYPES}
        records={records}
        search={search}
        onSearchChange={setSearch}
        defaultFilterProperty="role"
        iconOnly
        singleRow
        flush
        pinnedTab={tabs.map(({ id, label, icon, at, active, onSelect, onLeave }) => ({ id, label, icon, at, active, onSelect, onLeave }))}
        toolsHidden={!!pageTab}
        actions={pageTab?.actions}
      />
      {pageTab ? (
        pageTab.content
      ) : api.hydrated || !workspaceId ? (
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
            fitColumns
            renderCard={(record, visible) => (
              <GraphCard record={record} visible={visible} workspaceId={workspaceId} onOpen={() => onOpen(record.uri)} />
            )}
            renderLeading={(record) => (
              <span className="graph-logo-leading shrink-0 text-muted-foreground">
                <GraphLogoMark src={graphLogoSrc(workspaceId, record.uri, record.logoSrc, record.logoPath)} label={record.label} size={14} />
              </span>
            )}
            renderValue={(record, key) => <PropertyText record={record} propertyKey={key} />}
          />
        )
      ) : null}
    </div>
  );
}
