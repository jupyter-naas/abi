'use client';

/**
 * The named graphs as a database (the Datasets pattern, `components/database-view`):
 * Gallery and Table views, a search, filters, a sort, a grouping and the properties
 * shown, saved per workspace. Gallery shows the platform's data cards (`DataCard`,
 * as Vectors and Datasets).
 */
import { useMemo, useState, type ReactNode } from 'react';
import { LayoutGrid, Table2, type LucideIcon } from 'lucide-react';
import { useFormatter, useTranslations } from 'next-intl';
import { DataCard } from '@/components/data-card';
import { Badge } from '@/components/ui/badge';
import { createSchema, type DatabaseSchema, type PropertyDef, type ViewConfig } from '@/components/database-view/model';
import { useDatabaseViews, type DatabaseViewsOptions } from '@/components/database-view/use-database-views';
import { ViewBar, ViewTabs, type ViewTypeDef } from '@/components/database-view/view-bar';
import { DatabaseBody } from '@/components/database-view/views';
import type { ExplorerGraphMetrics, KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { msg, translate, useText, type Text } from '@/i18n/message';
import { formatter, type Formatter } from '@/i18n/format';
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
  /**
   * The owner workspace's name, `THIS_WORKSPACE` for the caller's, `OTHER_WORKSPACE` for one
   * without a name; null when placed nowhere. The views name the two markers.
   */
  owner: string | null;
  /** What the caller may do with the graph; null on the platform (its administrators read). */
  access: 'write' | 'read' | null;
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

/** The owner markers of a record (`owner`), named by the views in the page's language. */
export const THIS_WORKSPACE = '@this';
export const OTHER_WORKSPACE = '@other';

export function graphRecords(metrics: ExplorerGraphMetrics[], target: KnowledgeGraphTarget): GraphRecord[] {
  return metrics.map((graph) => {
    const ownerId = graph.owner_workspace_id ?? null;
    const owner =
      ownerId === null
        ? null
        : target.scope === 'workspace' && ownerId === target.workspaceId
          ? THIS_WORKSPACE
          : graph.owner_workspace_name || OTHER_WORKSPACE;
    return {
      uri: graph.uri,
      label: graph.label,
      role: graph.role_label || 'unknown',
      triples: graph.pending ? null : graph.triples ?? null,
      instances: graph.pending ? null : graph.named_individuals ?? null,
      classes: graph.pending ? null : graph.classes ?? null,
      owner,
      access: target.scope !== 'workspace' ? null : graph.can_write ? 'write' : 'read',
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

/** A figure in the page's language; "—" when unknown. A component passes its `useFormatter()`. */
export const formatCount = (value: number | null | undefined, format: Formatter = formatter()) =>
  value == null ? '—' : format.number(value);
/** "12 graphs". A component passes its `useText()`. */
export const graphsBadge = (count: number, text: (value: Text) => string = translate) =>
  text(msg('graph.graphsDatabase.badge', { count }));

const one = (value: string | null | undefined): string[] => (value ? [value] : []);
/** Numbers sort as numbers: zero-padded; an unknown one is blank, and blanks sort last. */
const numberKey = (value: number | null): string => (value === null ? '' : String(value).padStart(16, '0'));

const GRAPH_KEYS: GraphKey[] = ['name', 'description', 'role', 'iri', 'triples', 'instances', 'classes', 'owner', 'access', 'updated'];

export type GraphsSchema = DatabaseSchema<GraphRecord, GraphKey>;

/** The graphs' columns: `text` and `format` are the page's (`useText()`, `useFormatter()`). */
export function graphsSchema(text: (value: Text) => string, format: Formatter): GraphsSchema {
  const label = (key: GraphKey) => text(msg(`graph.graphsDatabase.columns.${key}`));
  const figure = (value: number | null) => (value === null ? [] : [format.number(value)]);
  const owner = (value: string | null) =>
    value === THIS_WORKSPACE
      ? [text(msg('graph.graphsDatabase.thisWorkspace'))]
      : value === OTHER_WORKSPACE
        ? [text(msg('graph.graphsDatabase.otherWorkspace'))]
        : one(value);
  const properties: PropertyDef<GraphRecord, GraphKey>[] = [
    { key: 'name', label: label('name'), type: 'title', values: (r) => [r.label] },
    { key: 'description', label: label('description'), type: 'text', values: (r) => one(r.description) },
    { key: 'role', label: label('role'), type: 'select', values: (r) => [r.role] },
    { key: 'iri', label: label('iri'), type: 'text', values: (r) => [r.uri] },
    { key: 'triples', label: label('triples'), type: 'text', values: (r) => figure(r.triples), sortValue: (r) => numberKey(r.triples) },
    { key: 'instances', label: label('instances'), type: 'text', values: (r) => figure(r.instances), sortValue: (r) => numberKey(r.instances) },
    { key: 'classes', label: label('classes'), type: 'text', values: (r) => figure(r.classes), sortValue: (r) => numberKey(r.classes) },
    { key: 'owner', label: label('owner'), type: 'select', values: (r) => owner(r.owner) },
    {
      key: 'access',
      label: label('access'),
      type: 'select',
      values: (r) => (r.access ? [text(msg(`graph.graphsDatabase.access.${r.access}`))] : []),
    },
    { key: 'updated', label: label('updated'), type: 'date', values: (r) => one(r.updatedAt?.slice(0, 10)), sortValue: (r) => r.updatedAt ?? '' },
  ];
  return createSchema<GraphRecord, GraphKey>(properties);
}

/** `graphsSchema` in a component, in the page's language. */
export function useGraphsSchema(): GraphsSchema {
  const text = useText();
  const format = useFormatter();
  return useMemo(() => graphsSchema(text, format), [text, format]);
}

const DEFAULT_VISIBLE: Record<GraphViewType, GraphKey[]> = {
  // A card: the role and access as badges, then triples, individuals and classes.
  gallery: ['role', 'access', 'triples', 'instances', 'classes'],
  table: ['role', 'triples', 'instances', 'classes', 'owner', 'access', 'updated'],
};

/** The properties a card shows as badges; the others are its facts. */
const BADGE_KEYS: GraphKey[] = ['role', 'access', 'owner'];

/** The views of a scope. Only a workspace's graphs say an access (the others are read only),
 *  and an organization's graph no owner workspace. */
export function graphViews(scope: KnowledgeGraphTarget['scope'], text: (value: Text) => string = translate): DatabaseViewsOptions<GraphKey, GraphViewType> {
  const types: Record<GraphViewType, string> = {
    gallery: text(msg('graph.graphsDatabase.views.gallery')),
    table: text(msg('graph.graphsDatabase.views.table')),
  };
  // The default views' names: the table lists the graphs (the Instances tab lists their instances).
  const names: Record<GraphViewType, string> = { gallery: types.gallery, table: text(msg('graph.graphsDatabase.views.graphs')) };
  const visible = (type: GraphViewType) =>
    DEFAULT_VISIBLE[type].filter((key) => scope === 'workspace' || (key !== 'access' && (scope === 'platform' || key !== 'owner')));
  const options: DatabaseViewsOptions<GraphKey, GraphViewType> = {
    // v3 dropped Board; v4 names the table "Graphs". Views saved before are not read back.
    storagePrefix: 'nexus.graph.graphs.views.v4',
    viewTypeLabels: types,
    propertyKeys: GRAPH_KEYS,
    titleKey: 'name',
    createView: (type, name) => ({
      name,
      type,
      visible: visible(type),
      filters: [],
      sort: null,
      groupBy: null,
    }),
    defaultViews: () => (['gallery', 'table'] as const).map((type) => options.createView(type, names[type])),
  };
  return options;
}

const VIEW_ICONS = { gallery: LayoutGrid, table: Table2 } as const;

/** The rows a view shows: its filters, the search, its sort, then its grouping. */
export function graphGroups(schema: GraphsSchema, records: GraphRecord[], view: ViewConfig<GraphKey, GraphViewType>, search: string) {
  const { applyFilters, applySearch, applySort, groupRecords } = schema;
  return groupRecords(applySort(applySearch(applyFilters(records, view.filters, view.columnFilters), search), view.sort), view.groupBy);
}

function PropertyText({ schema, record, propertyKey }: { schema: GraphsSchema; record: GraphRecord; propertyKey: GraphKey }) {
  const value = schema.propertyText(record, propertyKey);
  return <span className={value ? undefined : 'text-muted-foreground'}>{value || '—'}</span>;
}

/** A card's figure: "Counting…" while the graph is counted. */
function Figure({ schema, record, propertyKey }: { schema: GraphsSchema; record: GraphRecord; propertyKey: GraphKey }) {
  const t = useTranslations('graph.graphsDatabase');
  const tc = useTranslations('common');
  if (record.pending && (propertyKey === 'instances' || propertyKey === 'triples' || propertyKey === 'classes'))
    return <span className="text-muted-foreground">{tc('counting')}</span>;
  return <PropertyText schema={schema} record={record} propertyKey={propertyKey} />;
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
  const t = useTranslations('graph.graphsDatabase');
  const schema = useGraphsSchema();
  const badges = visible
    .filter((key) => BADGE_KEYS.includes(key))
    .map((key) => {
      const value = schema.propertyText(record, key);
      // A graph without a role says nothing about it on its card.
      if (key === 'role' && record.role === 'unknown') return null;
      return value ? (
        <Badge key={key} variant={key === 'access' && record.access === 'write' ? 'primary' : 'neutral'} title={schema.propertyByKey[key].label}>
          {value}
        </Badge>
      ) : null;
    })
    .filter(Boolean);
  if (record.unavailable.length > 0) {
    badges.push(
      <Badge key="unavailable" variant="warning" title={t('unavailable', { metrics: record.unavailable.join(', ') })}>
        {t('incomplete')}
      </Badge>,
    );
  }
  const facts = visible
    .filter((key) => !BADGE_KEYS.includes(key) && key !== 'name' && key !== 'description')
    .map((key) => ({ id: key, label: schema.propertyByKey[key].label, value: <Figure schema={schema} record={record} propertyKey={key} /> }));
  return (
    <DataCard
      iconNode={<GraphLogoMark src={graphLogoSrc(workspaceId, record.uri, record.logoSrc, record.logoPath)} label={record.label} size={32} />}
      title={record.label}
      titleHint={record.uri}
      badges={badges.length > 0 ? badges : undefined}
      summary={record.description ?? undefined}
      facts={facts}
      data-graph={record.uri}
      data-graph-logo={record.logo ? 'url' : record.logoPath ? 'path' : 'none'}
      aria-label={t('open', { name: record.label })}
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
  /** The tab's own bar, given the tabs to draw on its left; without one, the tabs alone. */
  bar?: (tabs: ReactNode) => ReactNode;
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
  const t = useTranslations('graph.graphsDatabase');
  const text = useText();
  const schema = useGraphsSchema();
  const options = useMemo(() => graphViews(target.scope, text), [target.scope, text]);
  const viewTypes = useMemo<ViewTypeDef<GraphViewType>[]>(
    () => (['gallery', 'table'] as const).map((type) => ({ type, label: options.viewTypeLabels[type], icon: VIEW_ICONS[type] })),
    [options],
  );
  const api = useDatabaseViews(workspaceId, options);
  const [search, setSearch] = useState('');
  const view = api.activeView;
  const shown = useMemo(() => graphGroups(schema, records, view, search), [schema, records, view, search]);
  const count = shown.reduce((n, group) => n + group.records.length, 0);
  const pageTab = tabs.find((tab) => tab.active);
  const pinned = tabs.map(({ id, label, icon, at, active, onSelect, onLeave }) => ({ id, label, icon, at, active, onSelect, onLeave }));

  return (
    <div className="graph-database">
      {pageTab?.bar ? pageTab.bar(<ViewTabs api={api} viewTypes={viewTypes} pinned={pinned} flush />) : <ViewBar
        api={api}
        schema={schema}
        viewTypes={viewTypes}
        records={records}
        search={search}
        onSearchChange={setSearch}
        defaultFilterProperty="role"
        iconOnly
        singleRow
        flush
        pinnedTab={pinned}
        toolsHidden={!!pageTab}
      />}
      {pageTab ? (
        pageTab.content
      ) : api.hydrated || !workspaceId ? (
        count === 0 ? (
          <p className="graph-database-empty">{t('noMatch')}</p>
        ) : (
          <DatabaseBody
            schema={schema}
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
            renderValue={(record, key) => <PropertyText schema={schema} record={record} propertyKey={key} />}
          />
        )
      ) : null}
    </div>
  );
}
