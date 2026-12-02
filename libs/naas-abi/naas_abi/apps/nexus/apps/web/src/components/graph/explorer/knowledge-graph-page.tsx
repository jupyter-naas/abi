'use client';

/**
 * The Knowledge graph page, one set of components for both places (the Datasets pattern):
 * the workspace feature (`/workspace/{id}/graph/explorer`, its graphs and the sidebar's
 * pickers) and Platform Settings › Data › Knowledge graph (every graph of the catalog,
 * over the platform administrators' routes). The URL's query is the page's state:
 *
 *   (no view, no class)          → the graphs as a database (`graph=` narrows them)
 *   graph=<one>&view=…           → that graph: its KPIs, then Instances · Network · Details
 *   view=… with 0 or 2+ graphs   → the instances across them, without KPIs
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { GraphStar, Plus, Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { Loading } from '@/components/ui/spinner';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import { SettingsBackButton } from '@/components/settings/settings-ui';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { computedNote } from '@/lib/computed-at';
import {
  explorerQuery,
  explorerRequest,
  explorerScope,
  pendingPollDelay,
  type ExplorerCatalog,
  type ExplorerKpis,
  type ExplorerOverview,
  type ExplorerView,
  type KnowledgeGraphTarget,
} from '@/lib/graph-explorer';
import { IndividualsTable, type ApiDiscoveryInstance } from '../individuals-table';
import { InstanceInspector } from '../instance-inspector';
import { preloadExplorerNetwork, ExplorerNetwork, type ExplorerNetworkData } from './explorer-network';
import { ExplorerClassDetails } from './explorer-class-details';
import { GraphsDatabase, formatCount, graphRecords, graphsBadge } from './graphs-database';
import '../instance-browser.css';
import './graph-explorer.css';

const DESCRIPTION: Record<KnowledgeGraphTarget['scope'], string> = {
  workspace: 'The named graphs this workspace reads: open one to explore its instances',
  platform: 'Every named graph of the triple store, by role',
};

// ── The graphs ───────────────────────────────────────────────────────────────

export interface KnowledgeGraphListProps {
  target: KnowledgeGraphTarget;
  /** The overview of the graphs left by the sidebar's filters. */
  overview: ExplorerOverview | null;
  loading: boolean;
  error: string | null;
  onRetry?: () => void;
  /** The graphs the sidebar picked; none is every graph. */
  filters: string[];
  onClearFilters?: () => void;
  onOpen: (uri: string) => void;
  /** Opens the create form; the button shows to a caller who may create a graph. */
  onNewGraph?: () => void;
  /** More controls at the top right (the platform: Browse and edit, Refresh). */
  actions?: ReactNode;
}

export function KnowledgeGraphList({
  target,
  overview,
  loading,
  error,
  onRetry,
  filters,
  onClearFilters,
  onOpen,
  onNewGraph,
  actions,
}: KnowledgeGraphListProps) {
  const records = useMemo(() => graphRecords(overview?.graph_metrics ?? [], target), [overview, target]);
  const labels = new Map((overview?.graphs ?? []).map((g) => [g.uri, g.label]));
  const canCreate = !!onNewGraph && overview?.permissions?.can_create_graph === true;
  const pending = overview?.pending?.length ?? 0;
  const computed = pending === 0 && records.length > 0 ? computedNote(overview?.computed_at) : null;

  let body: ReactNode;
  if (error)
    body = (
      <Notice tone="error">
        {error}{' '}
        {onRetry ? (
          <Button variant="link" size="sm" className="h-auto" onClick={onRetry}>
            Retry
          </Button>
        ) : null}
      </Notice>
    );
  else if (loading && !overview) body = <Loading label="Loading graphs…" />;
  else if (records.length === 0)
    body = (
      <EmptyState
        framed
        icon={<GraphStar size={20} />}
        title="No graphs yet"
        description={
          target.scope === 'workspace'
            ? 'Create a graph, or ask an administrator to share one with this workspace.'
            : 'The triple store holds no named graph yet.'
        }
      />
    );
  else
    body = (
      <GraphsDatabase
        target={target}
        workspaceId={target.scope === 'workspace' ? target.workspaceId : null}
        records={records}
        onOpen={onOpen}
      />
    );

  return (
    <div className="knowledge-graph-page" data-scope={target.scope}>
      <PageHeader
        title="Knowledge graph"
        description={DESCRIPTION[target.scope]}
        // What the database holds, after the sidebar's filters.
        badge={loading && !overview ? undefined : graphsBadge(records.length)}
        actions={
          canCreate || actions ? (
            <>
              {actions}
              {canCreate ? (
                <Button size="sm" onClick={onNewGraph}>
                  <Plus size={14} aria-hidden="true" />
                  New graph
                </Button>
              ) : null}
            </>
          ) : undefined
        }
      />
      {filters.length > 0 && onClearFilters ? (
        <p className="knowledge-graph-filtered" role="status">
          <span>Filtered:</span>
          <strong>{filters.map((uri) => labels.get(uri) ?? uri).join(', ')}</strong>
          <span aria-hidden="true">·</span>
          <button type="button" onClick={onClearFilters}>
            Clear
          </button>
        </p>
      ) : null}
      {pending > 0 && !error ? (
        <p className="knowledge-graph-note" role="status">
          Counting {pending} of {records.length} graphs… Their figures show as soon as they are counted.
        </p>
      ) : null}
      {computed && !error ? (
        <p className="knowledge-graph-note" role="status" data-testid="graphs-computed-at" title={overview?.computed_at ?? undefined}>
          {computed}
        </p>
      ) : null}
      {body}
    </div>
  );
}

// ── One graph ────────────────────────────────────────────────────────────────

export interface GraphKpi {
  label: string;
  value: string;
  /** The line under the value: what it counts, or why it is missing. */
  note?: string;
  title: string;
}

/** The KPIs of one graph's overview: Instances, Triples, Label coverage, then the breakdown. */
export function graphKpis(data: ExplorerOverview): { summary: GraphKpi[]; breakdown: GraphKpi[] } {
  const k = data.kpis;
  const counting = (data.pending ?? []).length > 0;
  const excluded = data.excluded ?? {};
  const missing = (key: keyof ExplorerKpis) =>
    counting ? 'Counting…' : (excluded[key] ?? []).length > 0 ? 'Could not be read' : undefined;
  const sameScope = (excluded.instances ?? []).join() === (excluded.labeled_instances ?? []).join();
  const coverage =
    k.instances && k.labeled_instances != null && sameScope ? Math.round((k.labeled_instances / k.instances) * 100) : null;
  const unlabeled =
    k.instances == null || k.labeled_instances == null || !sameScope ? null : k.instances - k.labeled_instances;
  const summary: GraphKpi[] = [
    {
      label: 'Instances',
      value: formatCount(k.instances),
      note: missing('instances') ?? 'Unique in this graph',
      title: 'Distinct typed IRIs in this graph. Schema declarations and blank nodes are excluded.',
    },
    {
      label: 'Triples',
      value: formatCount(k.triples),
      note: missing('triples') ?? 'Stored in this graph',
      title: 'Stored triples of this named graph.',
    },
    {
      label: 'Label coverage',
      value: coverage === null ? '—' : `${coverage}%`,
      note: missing('labeled_instances') ?? `${formatCount(k.labeled_instances)} labeled · ${formatCount(unlabeled)} missing`,
      title: 'Instances with a non-empty RDFS label in this graph.',
    },
  ];
  const breakdown: GraphKpi[] = (
    [
      ['Classes', 'classes', 'Distinct classes used by instances.'],
      ['Named individuals', 'named_individuals', 'Instances explicitly declared owl:NamedIndividual.'],
      ['Predicates', 'predicates', 'Distinct predicates used in this graph.'],
      ['Relationships', 'relations', 'Triples with an IRI object, excluding rdf:type.'],
      ['Literal values', 'literal_values', 'Triples with a literal object.'],
    ] as const
  ).map(([label, key, title]) => ({ label, value: formatCount(k[key]), note: missing(key), title }));
  return { summary, breakdown };
}

function KpiStrip({ items, label, wide }: { items: GraphKpi[]; label: string; wide?: boolean }) {
  return (
    <section className="graph-kpis" data-columns={wide ? 5 : 3} aria-label={label}>
      {items.map((kpi) => (
        <div className="graph-kpi" key={kpi.label} title={kpi.title}>
          <span>{kpi.label}</span>
          <strong>{kpi.value}</strong>
          {kpi.note ? <span className="graph-kpi-note">{kpi.note}</span> : null}
        </div>
      ))}
    </section>
  );
}

const TAB_ITEMS: TabItem<ExplorerView>[] = [
  { id: 'instances', label: 'Instances' },
  { id: 'network', label: 'Network' },
  { id: 'details', label: 'Details' },
];

export function GraphDetail({
  title,
  description,
  badge,
  onBack,
  overview,
  overviewError,
  tab,
  onTab,
  detailsDisabled,
  actions,
  children,
}: {
  title: string;
  description?: ReactNode;
  badge?: ReactNode;
  onBack: () => void;
  /** One graph's overview: its KPIs show above the tabs. None across several graphs. */
  overview: ExplorerOverview | null;
  overviewError?: string | null;
  tab: ExplorerView;
  onTab: (tab: ExplorerView) => void;
  /** Details describe one class: off until the sidebar picks one. */
  detailsDisabled: boolean;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const kpis = overview ? graphKpis(overview) : null;
  return (
    <div className="knowledge-graph-page knowledge-graph-detail">
      <PageHeader
        leading={<SettingsBackButton label="Knowledge graph" onClick={onBack} />}
        title={title}
        description={description}
        badge={badge}
        actions={actions}
      />
      {overviewError ? <Notice tone="error">{overviewError}</Notice> : null}
      {kpis ? (
        <>
          <KpiStrip items={kpis.summary} label="Overview" />
          <KpiStrip items={kpis.breakdown} label="Breakdown" wide />
        </>
      ) : null}
      <Tabs
        items={TAB_ITEMS.map((item) => (item.id === 'details' ? { ...item, disabled: detailsDisabled } : item))}
        value={tab}
        onChange={onTab}
        label="Graph views"
      />
      <div className="knowledge-graph-panel" role="tabpanel" aria-label={tab}>
        {children}
      </div>
    </div>
  );
}

// ── The instances of a graph (or of several) ─────────────────────────────────

export function InstancePanel({
  target,
  graphs,
  classes,
  catalog,
  allClasses,
  revision,
  view,
}: {
  target: KnowledgeGraphTarget;
  graphs: string[];
  classes: string[];
  catalog: ExplorerOverview['graphs'];
  allClasses: ExplorerOverview['classes'];
  revision: number;
  view: ExplorerView;
}) {
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : '';
  const [page, setPage] = useState(0);
  // Keep only presentation widths while the table remounts for paging/loading.
  const columnWidthsRef = useRef<Record<string, number>>({});
  const [search, setSearch] = useState('');
  const [submitted, setSubmitted] = useState('');
  const [selected, setSelected] = useState<ApiDiscoveryInstance | null>(null);
  const read = explorerRequest(target, view === 'network' ? 'network' : 'instances', {
    graph_uris: graphs,
    class_uris: classes,
    search: submitted,
    offset: page * 50,
    limit: 50,
  });
  const request = useGraphRequest<ExplorerNetworkData>(read.endpoint, read.body, view !== 'details');
  useEffect(() => {
    setSelected(null);
    if (view === 'network') void preloadExplorerNetwork().catch(() => {});
  }, [view]);
  // External mutations refresh the table as well as the KPIs.
  useEffect(() => {
    const refresh = () => setSelected(null);
    window.addEventListener('graph-cache-refresh', refresh);
    return () => window.removeEventListener('graph-cache-refresh', refresh);
  }, []);
  const labels = Object.fromEntries(catalog.map((g) => [g.uri, g.label]));
  const title =
    classes.length === 1
      ? allClasses.find((c) => c.uri === classes[0])?.label || classes[0].split(/[/#]/).pop() || 'Class instances'
      : classes.length
        ? `${classes.length} classes`
        : 'All instances';
  const graphLabel =
    graphs.length === 1 ? labels[graphs[0]] || 'Selected graph' : graphs.length ? `${graphs.length} graphs` : 'All graphs';
  const items = request.data?.items || [];
  // The inspector reads and edits through the workspace's routes: not on the platform.
  const inspect = target.scope === 'workspace';
  if (view === 'details') {
    return target.scope === 'workspace' && classes.length === 1 ? (
      <ExplorerClassDetails
        workspaceId={workspaceId}
        classUri={classes[0]}
        classInfo={allClasses.find((item) => item.uri === classes[0])}
      />
    ) : (
      <p className="graph-explorer-message">Select one class in the sidebar to see its definition.</p>
    );
  }
  return (
    <div className="graph-explorer-content" data-revision={revision}>
      <main className="graph-explorer-instance-main">
        <header className="graph-explorer-instance-heading">
          <div>
            <h3>{title}</h3>
            <p>
              {graphLabel} · {view === 'network' ? 'instances and their relationships' : inspect ? 'select an instance to inspect' : 'read only'}
            </p>
          </div>
          <form
            className="graph-explorer-search"
            onSubmit={(e) => {
              e.preventDefault();
              setSubmitted(search.trim());
              setPage(0);
              setSelected(null);
            }}
          >
            <Search size={14} />
            <input
              aria-label="Search instances"
              placeholder="Search instances, press Enter…"
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                if (!e.target.value) {
                  setSubmitted('');
                  setPage(0);
                  setSelected(null);
                }
              }}
            />
          </form>
        </header>
        <div className="graph-explorer-table" aria-busy={request.loading}>
          {request.loading ? (
            <p className="graph-explorer-message" role="status">
              Loading instances…
            </p>
          ) : request.error ? (
            <p className="graph-explorer-message" role="alert">
              {request.error}
              <button onClick={request.retry}>Retry</button>
            </p>
          ) : !items.length ? (
            <p className="graph-explorer-message">
              {submitted ? 'No instances match this search.' : 'No instances in this selection.'}
            </p>
          ) : view === 'network' ? (
            <ExplorerNetwork
              data={request.data!}
              selected={selected}
              onSelect={setSelected}
              scopeKey={JSON.stringify([target, graphs, classes, submitted, page])}
            />
          ) : (
            <IndividualsTable
              instances={items}
              workspaceId={workspaceId}
              graphUri=""
              graphLabels={labels}
              columnWidthsRef={columnWidthsRef}
              onDeleted={() => request.retry()}
              readOnly
              onOpen={inspect ? setSelected : undefined}
            />
          )}
        </div>
        <footer className="graph-explorer-instance-footer">
          <span>
            {request.loading
              ? 'Loading…'
              : request.error
                ? 'Unavailable'
                : `${items.length ? page * 50 + 1 : 0}–${page * 50 + items.length} graph memberships`}{' '}
            {view === 'network'
              ? `· ${request.data?.neighbors?.length || 0} related resources · ${request.data?.relations?.length || 0} relationships${request.data?.relations_truncated ? ' (first 200 shown)' : ''}`
              : '· one row per instance per graph'}
          </span>
          <button
            type="button"
            disabled={!page || request.loading}
            onClick={() => {
              setPage((p) => p - 1);
              setSelected(null);
            }}
          >
            Previous
          </button>
          <button
            type="button"
            disabled={request.loading || !!request.error || !request.data?.has_more}
            onClick={() => {
              setPage((p) => p + 1);
              setSelected(null);
            }}
          >
            Next
          </button>
        </footer>
      </main>
      {inspect && selected?.graph_uri && (
        <aside className="graph-instance-panel">
          <InstanceInspector
            key={`${selected.graph_uri}:${selected.uri}`}
            instance={selected}
            graphUri={selected.graph_uri}
            graphLabel={labels[selected.graph_uri]}
            workspaceId={workspaceId}
            onClose={() => setSelected(null)}
            onSelectInstance={(instance) => setSelected({ ...instance, properties: {}, graph_uri: selected.graph_uri })}
          />
        </aside>
      )}
    </div>
  );
}

// ── The page ─────────────────────────────────────────────────────────────────

/** The overview of `graphs`, polled quietly (backing off) while snapshots are computed. */
function useOverview(target: KnowledgeGraphTarget, graphs: string[], enabled: boolean) {
  const read = explorerRequest(target, 'overview', { graph_uris: graphs });
  const overview = useGraphRequest<ExplorerOverview>(read.endpoint, read.body, enabled);
  const attempt = useRef(0);
  const pending = overview.data?.pending?.length ?? 0;
  const refresh = overview.refresh;
  useEffect(() => {
    if (!pending) {
      attempt.current = 0;
      return;
    }
    const timer = window.setTimeout(refresh, pendingPollDelay(attempt.current++));
    return () => window.clearTimeout(timer);
  }, [overview.data, pending, refresh]);
  return overview;
}

export function KnowledgeGraphPage({
  target,
  basePath,
  catalog,
  onNewGraph,
  actions,
}: {
  target: KnowledgeGraphTarget;
  /** The page's path: its query (graph, class, view) is the page's state. */
  basePath: string;
  /** The graphs and classes of the selection (labels, the Details tab). */
  catalog: { data: ExplorerCatalog | null; revision: number };
  onNewGraph?: () => void;
  actions?: ReactNode;
}) {
  const router = useRouter();
  const query = useSearchParams().toString();
  const scope = explorerScope(query);
  const classes = scope.activeClass ? [scope.activeClass] : scope.classes;
  const single = scope.graphs.length === 1 ? scope.graphs[0] : null;
  // KPIs describe one graph: the list has none, nor the instances across several graphs.
  const overview = useOverview(target, scope.graphs, scope.dashboard || single !== null);
  const navigate = (changes: Record<string, string | string[] | null>) => {
    const next = explorerQuery(query, changes);
    router.push(next ? `${basePath}?${next}` : basePath, { scroll: false });
  };

  if (scope.dashboard)
    return (
      <KnowledgeGraphList
        target={target}
        overview={overview.data}
        loading={overview.loading}
        error={overview.error}
        onRetry={overview.retry}
        filters={scope.graphs}
        onClearFilters={() => navigate({ graph: null })}
        onOpen={(uri) => navigate({ graph: [uri], class: null, classFilter: null, view: 'instances' })}
        onNewGraph={onNewGraph}
        actions={actions}
      />
    );

  const graphsCatalog = catalog.data?.graphs ?? overview.data?.graphs ?? [];
  const graph = single ? graphsCatalog.find((g) => g.uri === single) : undefined;
  const view: ExplorerView = scope.view === 'details' && classes.length !== 1 ? 'instances' : scope.view;
  return (
    <GraphDetail
      title={single ? graph?.label || single.split(/[/#]/).pop() || single : scope.graphs.length ? `${scope.graphs.length} graphs` : 'All graphs'}
      description={single ?? 'The instances across the selected graphs'}
      badge={graph?.role_label}
      onBack={() => navigate({ graph: null, class: null, classFilter: null, view: null })}
      overview={single ? overview.data : null}
      overviewError={single ? overview.error : null}
      tab={view}
      onTab={(next) => navigate({ view: next })}
      detailsDisabled={target.scope !== 'workspace' || classes.length !== 1}
      actions={actions}
    >
      <InstancePanel
        key={JSON.stringify([target, scope.graphs, classes])}
        target={target}
        graphs={scope.graphs}
        classes={classes}
        catalog={graphsCatalog}
        allClasses={catalog.data?.classes ?? []}
        revision={catalog.revision}
        view={view}
      />
    </GraphDetail>
  );
}
