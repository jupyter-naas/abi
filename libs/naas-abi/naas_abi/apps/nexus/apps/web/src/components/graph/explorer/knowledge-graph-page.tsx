'use client';

/**
 * The Knowledge graph page, one set of components for both places (the Datasets pattern):
 * the workspace feature (`/workspace/{id}/graph/explorer`, its graphs and the sidebar's
 * pickers) and Platform Settings › Data › Knowledge graph (every graph of the catalog,
 * over the platform administrators' routes). The URL's query is the page's state:
 *
 *   (no view, no class)              → the graphs as a database (`graph=` narrows them)
 *   graph=<one>&view=…               → that graph's tabs, as an ontology's (`graph-tabs-page.tsx`):
 *                                      instances (Overview) · network · individuals · details
 *   view=individual&selected=<iri>   → an individual's page, as a term's (`graph-individual-page.tsx`)
 *   0 or 2+ graphs, no class         → the graphs as a database too, narrowed to them; its tabs:
 *                                      Gallery · Knowledge (`tab=knowledge`, their overview as
 *                                      one) · Graphs (the table) · Instances (`tab=instances`)
 *   class= / classFilter=            → the instances of those classes (the sidebar's picks)
 *
 * Instances across graphs or of a class are one table everywhere (`graphs-instances-table.tsx`);
 * a row opens the instance's page (the workspace only).
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { GraphStar, Orbit, Plus, Rows3 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyState } from '@/components/ui/empty-state';
import { KpiCard } from '@/components/ui/kpi-card';
import { Notice } from '@/components/ui/notice';
import { PageHeader } from '@/components/ui/page-header';
import { Loading } from '@/components/ui/spinner';
import { SettingsBackButton } from '@/components/settings/settings-ui';
import { useGraphRequest } from '@/hooks/use-graph-request';
import { useClassBuckets } from '@/hooks/use-class-buckets';
import { useFormatter, useTranslations } from 'next-intl';
import { msg, useText, type Message } from '@/i18n/message';
import type { Formatter } from '@/i18n/format';
import { classDefinitionHref } from '@/lib/graph-instance-browser';
import { individualPage, individualPageQuery, individualReturn } from '@/lib/graph-explorer-page';
import {
  explorerQuery,
  explorerRequest,
  explorerScope,
  pendingPollDelay,
  type ExplorerCatalog,
  type ExplorerClass,
  type ExplorerKpis,
  type ExplorerOverview,
  type KnowledgeGraphTarget,
} from '@/lib/graph-explorer';
import { GraphIndividualPage } from './graph-individual-page';
import { GraphsInstancesTable, InstancesBar, useGraphsInstances } from './graphs-instances-table';
import { GraphTabsPage } from './graph-tabs-page';
import { GraphsDatabase, formatCount, graphRecords, graphsBadge, type GraphRecord, type GraphsPageTab } from './graphs-database';
import { GraphsKnowledge } from './graphs-knowledge';
import '../instance-browser.css';
import './graph-explorer.css';


// ── The graphs ───────────────────────────────────────────────────────────────

const sum = (values: Array<number | null>) => values.reduce<number>((total, value) => total + (value ?? 0), 0);

/** The figures over the graphs the page lists (after the sidebar's filters): how many,
 *  their triples, the distinct owl:NamedIndividual resources, and the distinct classes
 *  those resources use as rdf:type, other than owl:NamedIndividual. */
export function graphsKpis(
  records: GraphRecord[],
  classes: number | null | undefined,
  individuals: number | null | undefined,
) {
  return {
    graphs: records.length,
    triples: sum(records.map((record) => record.triples)),
    instances: individuals ?? null,
    classes: classes ?? null,
  };
}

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
  /** The tab beside the views (`tab=`): Knowledge or Instances; none shows the views. */
  tab?: GraphsListTab | null;
  onTab?: (tab: GraphsListTab | null) => void;
  /** The catalog's classes: the Knowledge tab's labels and buckets, the Instances tab's. */
  classes?: ExplorerClass[];
  /** A class of the Knowledge tab: its instances across the graphs listed. */
  onOpenClass?: (classUri: string) => void;
  /** A row of the Instances tab: the instance's page. */
  onOpenInstance?: (uri: string, graphUri: string) => void;
}

/** What each scope lists, and says when it holds none (`graph.knowledgeGraphPage`). */
const DESCRIPTIONS = {
  workspace: 'descriptionWorkspace',
  platform: 'descriptionPlatform',
  organization: 'descriptionOrganization',
} as const;
const NO_GRAPHS = {
  workspace: 'noGraphsWorkspace',
  platform: 'noGraphsPlatform',
  organization: 'noGraphsOrganization',
} as const;

export type GraphsListTab = 'knowledge' | 'instances';
export const graphsListTab = (query: string): GraphsListTab | null => {
  const tab = new URLSearchParams(query).get('tab');
  return tab === 'knowledge' || tab === 'instances' ? tab : null;
};

/** The most graphs one read of the explorer takes (the API's `ExplorerRequest`). */
const MAX_READ_GRAPHS = 500;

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
  tab = null,
  onTab,
  classes = [],
  onOpenClass,
  onOpenInstance,
}: KnowledgeGraphListProps) {
  const t = useTranslations('graph.knowledgeGraphPage');
  const tc = useTranslations('common');
  const records = useMemo(() => graphRecords(overview?.graph_metrics ?? [], target), [overview, target]);
  const { bucketOf } = useClassBuckets(target.scope === 'workspace' ? target.workspaceId : null, classes);
  // The Instances tab's rows: the sidebar's A-Z preview (read once for both), then 50 more at a time.
  const graphLabels = useMemo(() => Object.fromEntries(records.map((record) => [record.uri, record.label])), [records]);
  // An organization or the platform is asked for the graphs listed here, up to what one read
  // takes; a workspace's index lists its own without naming them.
  const instanceGraphs =
    filters.length > 0 || target.scope === 'workspace' || records.length > MAX_READ_GRAPHS ? filters : records.map((record) => record.uri);
  const instances = useGraphsInstances(target, instanceGraphs, [], tab === 'instances' && !!overview, bucketOf, graphLabels, records.length > 1);
  const pageTabs: GraphsPageTab[] = onTab
    ? [
        {
          id: 'knowledge',
          label: t('tabs.knowledge'),
          icon: Orbit,
          at: 'first',
          active: tab === 'knowledge',
          onSelect: () => onTab('knowledge'),
          onLeave: () => onTab(null),
          content: (
            <GraphsKnowledge
              target={target}
              graphs={filters}
              records={records}
              overview={overview}
              overviewError={error}
              classes={classes}
              onOpenClass={(uri) => onOpenClass?.(uri)}
              onOpenInstances={() => onTab('instances')}
              onOpenGraph={onOpen}
            />
          ),
        },
        {
          id: 'instances',
          label: tc('instances'),
          icon: Rows3,
          at: 'last',
          active: tab === 'instances',
          onSelect: () => onTab('instances'),
          onLeave: () => onTab(null),
          content: (
            <GraphsInstancesTable
              instances={instances}
              onOpen={onOpenInstance ? (row) => onOpenInstance(row.uri, row.graphUri) : undefined}
            />
          ),
          bar: (tabs) => <InstancesBar instances={instances} tabs={tabs} />,
        },
      ]
    : [];
  const labels = new Map((overview?.graphs ?? []).map((g) => [g.uri, g.label]));
  const canCreate = !!onNewGraph && overview?.permissions?.can_create_graph === true;
  const kpis = graphsKpis(records, overview?.kpis.classes, overview?.kpis.named_individuals);

  let body: ReactNode;
  if (error)
    body = (
      <Notice tone="error">
        {error}{' '}
        {onRetry ? (
          <Button variant="link" size="sm" className="h-auto" onClick={onRetry}>
            {tc('retry')}
          </Button>
        ) : null}
      </Notice>
    );
  else if (loading && !overview) body = <Loading label={t('loadingGraphs')} />;
  else if (records.length === 0)
    body = (
      <EmptyState
        framed
        icon={<GraphStar size={20} />}
        title={t('noGraphs')}
        description={t(NO_GRAPHS[target.scope])}
      />
    );
  else
    body = (
      <GraphsDatabase
        target={target}
        workspaceId={target.scope === 'workspace' ? target.workspaceId : null}
        records={records}
        onOpen={onOpen}
        tabs={pageTabs}
      />
    );

  return (
    <div className="knowledge-graph-page" data-scope={target.scope}>
      <PageHeader
        title={tc('knowledgeGraph')}
        description={t(DESCRIPTIONS[target.scope])}
        // What the database holds, after the sidebar's filters.
        badge={loading && !overview ? undefined : graphsBadge(records.length)}
        actions={
          canCreate || actions ? (
            <>
              {actions}
              {canCreate ? (
                <Button size="sm" onClick={onNewGraph}>
                  <Plus size={14} aria-hidden="true" />
                  {t('newGraph')}
                </Button>
              ) : null}
            </>
          ) : undefined
        }
      />
      {filters.length > 0 && onClearFilters ? (
        <p className="knowledge-graph-filtered" role="status">
          <span>{t('filtered')}</span>
          <strong>{filters.map((uri) => labels.get(uri) ?? uri).join(', ')}</strong>
          <span aria-hidden="true">·</span>
          <button type="button" onClick={onClearFilters}>
            {tc('clear')}
          </button>
        </p>
      ) : null}
      {!error && records.length > 0 ? (
        <div className="knowledge-graph-kpis" role="group" aria-label={t('figuresLabel')} data-testid="graphs-kpis">
          <KpiCard
            label={tc('graphs')}
            value={formatCount(kpis.graphs)}
            hint={<span title={t('figures.graphs.title')}>{t('figures.graphs.hint')}</span>}
          />
          <KpiCard
            label={tc('classes')}
            value={formatCount(kpis.classes)}
            hint={<span title={t('figures.classes.title')}>{t('figures.classes.hint')}</span>}
          />
          <KpiCard
            label={tc('instances')}
            value={formatCount(kpis.instances)}
            hint={<span title={t('figures.instances.title')}>{t('figures.instances.hint')}</span>}
          />
          <KpiCard
            label={t('figures.triples.label')}
            value={formatCount(kpis.triples)}
            hint={<span title={t('figures.triples.title')}>{t('figures.triples.hint')}</span>}
          />
        </div>
      ) : null}
      {body}
    </div>
  );
}

// ── One graph ────────────────────────────────────────────────────────────────

export interface GraphKpi {
  /** Its stable id (the React key). */
  id: string;
  label: Message;
  value: string;
  /** The line under the value: what it counts, or why it is missing. */
  note?: Message;
  title: Message;
}

const KPI = 'graph.knowledgeGraphPage.kpis' as const;

/** The KPIs of one graph's overview: Instances, Triples, Label coverage, then the breakdown. */
export function graphKpis(data: ExplorerOverview, format: Formatter): { summary: GraphKpi[]; breakdown: GraphKpi[] } {
  const k = data.kpis;
  const counting = (data.pending ?? []).length > 0;
  const excluded = data.excluded ?? {};
  const count = (value: number | null | undefined) => (value == null ? '—' : format.number(value));
  const missing = (key: keyof ExplorerKpis): Message | undefined =>
    counting ? msg(`${KPI}.counting`) : (excluded[key] ?? []).length > 0 ? msg(`${KPI}.unreadable`) : undefined;
  const sameScope = (excluded.instances ?? []).join() === (excluded.labeled_instances ?? []).join();
  const coverage =
    k.instances && k.labeled_instances != null && sameScope ? Math.round((k.labeled_instances / k.instances) * 100) : null;
  const unlabeled =
    k.instances == null || k.labeled_instances == null || !sameScope ? null : k.instances - k.labeled_instances;
  const summary: GraphKpi[] = [
    {
      id: 'instances',
      label: msg(`${KPI}.instances.label`),
      value: count(k.instances),
      note: missing('instances') ?? msg(`${KPI}.instances.note`),
      title: msg(`${KPI}.instances.title`),
    },
    {
      id: 'triples',
      label: msg(`${KPI}.triples.label`),
      value: count(k.triples),
      note: missing('triples') ?? msg(`${KPI}.triples.note`),
      title: msg(`${KPI}.triples.title`),
    },
    {
      id: 'coverage',
      label: msg(`${KPI}.coverage.label`),
      value: coverage === null ? '—' : format.number(coverage / 100, { style: 'percent' }),
      note: missing('labeled_instances') ?? msg(`${KPI}.coverage.note`, { labeled: count(k.labeled_instances), missing: count(unlabeled) }),
      title: msg(`${KPI}.coverage.title`),
    },
  ];
  const breakdown: GraphKpi[] = (['classes', 'named_individuals', 'predicates', 'relations', 'literal_values'] as const).map((key) => ({
    id: key,
    label: msg(`${KPI}.breakdown.${key}.label`),
    value: count(k[key]),
    note: missing(key),
    title: msg(`${KPI}.breakdown.${key}.title`),
  }));
  return { summary, breakdown };
}

function KpiStrip({ items, label, wide }: { items: GraphKpi[]; label: string; wide?: boolean }) {
  const text = useText();
  return (
    <section className="graph-kpis" data-columns={wide ? 5 : 3} aria-label={label}>
      {items.map((kpi) => (
        <div className="graph-kpi" key={kpi.id} title={text(kpi.title)}>
          <span>{text(kpi.label)}</span>
          <strong>{kpi.value}</strong>
          {kpi.note ? <span className="graph-kpi-note">{text(kpi.note)}</span> : null}
        </div>
      ))}
    </section>
  );
}

/** One graph's page (or the selection's): the header, the graph's KPIs, then its instances. */
export function GraphDetail({
  title,
  description,
  badge,
  onBack,
  overview,
  overviewError,
  actions,
  children,
}: {
  title: string;
  description?: ReactNode;
  badge?: ReactNode;
  onBack: () => void;
  /** One graph's overview: its KPIs show under the header. None across several graphs. */
  overview?: ExplorerOverview | null;
  overviewError?: string | null;
  actions?: ReactNode;
  children: ReactNode;
}) {
  const t = useTranslations('graph.knowledgeGraphPage');
  const tCommon = useTranslations('common');
  const format = useFormatter();
  const kpis = overview ? graphKpis(overview, format) : null;
  return (
    <div className="knowledge-graph-page knowledge-graph-detail">
      <PageHeader
        leading={<SettingsBackButton label={tCommon('knowledgeGraph')} onClick={onBack} />}
        title={title}
        description={description}
        badge={badge}
        actions={actions}
      />
      {overviewError ? <Notice tone="error">{overviewError}</Notice> : null}
      {kpis ? (
        <>
          <KpiStrip items={kpis.summary} label={tCommon('overview')} />
          <KpiStrip items={kpis.breakdown} label={t('breakdown')} wide />
        </>
      ) : null}
      {children}
    </div>
  );
}

// ── The page ─────────────────────────────────────────────────────────────────

/** An individual's page, with the buckets of the graph's classes. */
function IndividualRoute({ classes, workspaceId, ...props }: Omit<Parameters<typeof GraphIndividualPage>[0], 'bucketOf'> & { classes: ExplorerClass[] }) {
  const { bucketOf } = useClassBuckets(workspaceId, classes);
  return <GraphIndividualPage workspaceId={workspaceId} bucketOf={bucketOf} {...props} />;
}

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
  catalog: { data: ExplorerCatalog | null };
  onNewGraph?: () => void;
  actions?: ReactNode;
}) {
  const t = useTranslations('graph.knowledgeGraphPage');
  const tInstances = useTranslations('graph.knowledgeGraphPage.instances');
  const tCommon = useTranslations('common');
  const text = useText();
  const router = useRouter();
  const query = useSearchParams().toString();
  const scope = explorerScope(query);
  const classes = scope.activeClass ? [scope.activeClass] : scope.classes;
  const single = scope.graphs.length === 1 ? scope.graphs[0] : null;
  // KPIs describe one graph: the list has none, nor the instances across several graphs, nor
  // a class's instances (the page is then their table alone).
  const kpisShown = single !== null && classes.length === 0;
  // Several graphs (or none) without a class: the graphs' database, narrowed to them.
  const listed = scope.dashboard || (single === null && classes.length === 0);
  const overview = useOverview(target, scope.graphs, listed || kpisShown);
  const go = (next: string) => router.push(next ? `${basePath}?${next}` : basePath, { scroll: false });
  const navigate = (changes: Record<string, string | string[] | null>) => go(explorerQuery(query, changes));
  // An instance's page reads and edits through the workspace's routes.
  const openInstance =
    target.scope === 'workspace' ? (uri: string, graphUri: string) => go(individualPageQuery(query, uri, { from: null, graph: graphUri })) : undefined;
  const toList = () => navigate({ graph: null, class: null, classFilter: null, view: null, selected: null, selectedGraph: null, from: null, tab: null });
  const graphsCatalog = catalog.data?.graphs ?? overview.data?.graphs ?? [];
  const individual = individualPage(query);

  // An individual's page, as a term's on the Ontology page (it reads the workspace's routes).
  if (individual?.graph && target.scope === 'workspace') {
    const back = individualReturn(query);
    const meta = graphsCatalog.find((g) => g.uri === individual.graph);
    return (
      <IndividualRoute
        key={`${individual.graph}|${individual.uri}`}
        workspaceId={target.workspaceId}
        graphUri={individual.graph}
        graphLabel={meta?.label}
        uri={individual.uri}
        classes={catalog.data?.classes ?? []}
        canWrite={meta?.can_write === true}
        backLabel={text(back.label)}
        onBack={() => go(back.query)}
        onClose={() => (single ? go(explorerQuery(back.query, { view: 'instances' })) : toList())}
        onOpenIndividual={(uri) => go(individualPageQuery(query, uri))}
        individualHref={(uri) => `${basePath}?${individualPageQuery(query, uri)}`}
      />
    );
  }

  if (listed)
    return (
      <KnowledgeGraphList
        target={target}
        overview={overview.data}
        loading={overview.loading}
        error={overview.error}
        onRetry={overview.retry}
        filters={scope.graphs}
        onClearFilters={() => navigate({ graph: null })}
        onOpen={(uri) => navigate({ graph: [uri], class: null, classFilter: null, view: 'instances', tab: null })}
        onNewGraph={onNewGraph}
        actions={actions}
        tab={graphsListTab(query)}
        onTab={(next) => navigate({ tab: next })}
        classes={catalog.data?.classes ?? []}
        onOpenClass={(uri) => navigate({ classFilter: [uri], class: null, view: 'instances', tab: null })}
        onOpenInstance={openInstance}
      />
    );

  const graph = single ? graphsCatalog.find((g) => g.uri === single) : undefined;
  // Not the caller's to read, or gone: no tabs nor tools over a graph with nothing to show.
  if (kpisShown && overview.unavailable)
    return (
      <GraphDetail title={tCommon('knowledgeGraph')} onBack={toList}>
        <EmptyState
          framed
          icon={<GraphStar size={20} />}
          title={t('unavailable')}
          description={t('unavailableDescription')}
          action={
            <Button size="sm" variant="secondary" onClick={toList}>
              {tInstances('allGraphs')}
            </Button>
          }
        />
      </GraphDetail>
    );
  // One graph: its tabs, as an ontology's.
  if (single && kpisShown)
    return (
      <GraphTabsPage
        key={single}
        target={target}
        graphUri={single}
        graph={graph}
        classes={catalog.data?.classes ?? []}
        overview={overview.data}
        overviewError={overview.error}
        actions={actions}
        query={query}
        onNavigate={go}
        onBack={toList}
      />
    );
  return (
    <ClassInstances
      key={JSON.stringify([target, scope.graphs, classes])}
      target={target}
      graphs={scope.graphs}
      classes={classes}
      catalog={graphsCatalog}
      allClasses={catalog.data?.classes ?? []}
      actions={actions}
      onBack={toList}
      onOpen={openInstance}
    />
  );
}

/** The instances of the classes picked, over the graphs picked (or all): their table alone. */
export function ClassInstances({
  target,
  graphs,
  classes,
  catalog,
  allClasses,
  actions,
  onBack,
  onOpen,
}: {
  target: KnowledgeGraphTarget;
  graphs: string[];
  classes: string[];
  catalog: ExplorerOverview['graphs'];
  allClasses: ExplorerClass[];
  actions?: ReactNode;
  onBack: () => void;
  onOpen?: (uri: string, graphUri: string) => void;
}) {
  const t = useTranslations('graph.knowledgeGraphPage.instances');
  const tc = useTranslations('common');
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : null;
  const { bucketOf } = useClassBuckets(workspaceId, allClasses);
  const labels = useMemo(() => Object.fromEntries(catalog.map((g) => [g.uri, g.label])), [catalog]);
  const instances = useGraphsInstances(target, graphs, classes, true, bucketOf, labels, graphs.length !== 1 && catalog.length > 1);
  const only = classes.length === 1 ? classes[0] : null;
  const known = only ? allClasses.find((c) => c.uri === only) : undefined;
  return (
    <GraphDetail
      title={only ? known?.label || only.split(/[/#]/).pop() || t('classInstances') : tc('classCount', { count: classes.length })}
      description={
        <>
          {graphs.length === 1 ? labels[graphs[0]] || t('selectedGraph') : graphs.length ? tc('graphCount', { count: graphs.length }) : t('allGraphs')}
          {workspaceId && only ? (
            <>
              {' · '}
              <Link href={classDefinitionHref(workspaceId, only)} title={only} className="hover:underline" data-action="open-class">
                {t('openInOntology')}
              </Link>
            </>
          ) : null}
        </>
      }
      badge={known ? tc('instanceCount', { count: known.count }) : undefined}
      onBack={onBack}
      actions={actions}
    >
      <InstancesBar instances={instances} />
      <GraphsInstancesTable instances={instances} onOpen={onOpen ? (row) => onOpen(row.uri, row.graphUri) : undefined} />
    </GraphDetail>
  );
}
