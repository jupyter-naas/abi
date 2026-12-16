'use client';

/**
 * One graph opened from the Knowledge graph, laid out as an ontology opened from the Ontology
 * page (`ontology-detail-page`): back to the graphs and close, then the tabs
 *
 *   Overview     its title, its Triples · Individuals · Relationships · Classes, its knowledge universe
 *                and its composition (BFO buckets, classes, relation types)
 *   Network      the exploration workspace (Explore · Clusters · Paths · Timeline)
 *   Individuals  its individuals as a database (Table · Gallery), as an ontology's Terms, with Export
 *   Details      the graph's own fields, as an ontology's Details
 *
 * An individual opens its own page (`graph-individual-page`).
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import dynamic from 'next/dynamic';
import { ArrowLeft, ArrowRight, GraphStar, X } from 'lucide-react';
import { InstanceHeader } from '@/components/access/instance-header';
import { Card } from '@/components/ui/card';
import { KpiCard } from '@/components/ui/kpi-card';
import { Notice } from '@/components/ui/notice';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import { useClassBuckets } from '@/hooks/use-class-buckets';
import type { BfoBucketDef } from '@/lib/bfo-buckets';
import { explorerQuery, type ExplorerClass, type ExplorerGraph, type ExplorerKpis, type ExplorerOverview, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import { GRAPH_TABS, graphTab, graphTabQuery, individualPageQuery, individualRecords, type GraphTab } from '@/lib/graph-explorer-page';
import { GraphIndividualsDatabase, useGraphIndividuals } from './graph-individuals-database';
import { GraphKnowledgeComposition } from './graph-knowledge-composition';
import { GraphNetworkWorkspace } from './graph-network-workspace';
import { formatCount } from './graphs-database';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/account/profile/profile.css';
import '@/components/access/instance-header.css';
import '@/components/access/policies/policies.css';
import '@/components/ontology/ontology-dashboard.css';
import '@/components/ontology/ontology-page.css';
import '@/components/shell/sidebar/ontology-dictionary-entry.css';
import './graph-explorer.css';

const TABS: TabItem<GraphTab>[] = GRAPH_TABS;

/** The 3D view loads with its own code (three.js), once the Overview shows it. */
const GraphKnowledgeUniverse = dynamic(() => import('./graph-knowledge-universe'), {
  ssr: false,
  loading: () => <p className="ontology-dashboard-empty">Loading the knowledge universe…</p>,
});
const localName = (uri: string) => uri.split(/[#/]/).filter(Boolean).pop() || uri;

/** The four figures of a graph's Overview, each opening the tab that shows what it counts. */
export function graphOverviewKpis(data: ExplorerOverview | null) {
  const k = data?.kpis;
  const counting = (data?.pending ?? []).length > 0;
  const note = (key: keyof ExplorerKpis) =>
    counting ? 'Counting…' : (data?.excluded?.[key] ?? []).length > 0 ? 'Could not be read' : undefined;
  return [
    { key: 'triples', label: 'Triples', value: formatCount(k?.triples), note: note('triples'), tab: 'details', title: 'Stored triples of this named graph.' },
    { key: 'instances', label: 'Individuals', value: formatCount(k?.instances), note: note('instances'), tab: 'individuals', title: 'Distinct typed IRIs in this graph. Schema declarations and blank nodes are excluded.' },
    { key: 'relations', label: 'Relationships', value: formatCount(k?.relations), note: note('relations'), tab: 'network', title: 'Triples with an IRI object, excluding rdf:type.' },
    { key: 'classes', label: 'Classes', value: formatCount(k?.classes), note: note('classes'), tab: 'individuals', title: 'Distinct classes used by the individuals of this graph.' },
  ] as const;
}

function readOnlyText(id: string, label: string, value: string, multiline = false) {
  const shared = {
    id,
    value,
    readOnly: true,
    'aria-readonly': true as const,
    placeholder: 'Not specified',
    className: 'account-profile-field-input account-profile-field-input-readonly',
  };
  return (
    <div className={multiline ? 'account-profile-field access-policy-description-field' : 'account-profile-field'} key={id}>
      <label className="account-profile-field-label" htmlFor={id}>
        {label}
      </label>
      {multiline ? <textarea {...shared} rows={3} className={`${shared.className} ontology-term-field-area`} /> : <input type="text" {...shared} />}
    </div>
  );
}

/** The graph's Details, as an ontology's: its header, then its fields, read only. */
function GraphDetails({ target, graphUri, graph, overview }: { target: KnowledgeGraphTarget; graphUri: string; graph?: ExplorerGraph; overview: ExplorerOverview | null }) {
  const metrics = overview?.graph_metrics?.find((item) => item.uri === graphUri);
  const k = overview?.kpis;
  const owner = metrics?.owner_workspace_id
    ? target.scope === 'workspace' && metrics.owner_workspace_id === target.workspaceId
      ? 'This workspace'
      : metrics.owner_workspace_name || 'Another workspace'
    : '';
  const access = target.scope === 'platform' ? '' : (graph?.can_write ?? metrics?.can_write) ? 'Read and write' : 'Read only';
  const role = graph?.role_label || metrics?.role_label || '';
  const coverage = k?.instances && k.labeled_instances != null ? `${Math.round((k.labeled_instances / k.instances) * 100)}%` : '';
  const label = graph?.label || metrics?.label || localName(graphUri);
  const figure = (value: number | null | undefined) => (value == null ? '' : value.toLocaleString());
  return (
    <article className="min-w-0 flex-1" aria-label={label}>
      <div className="access-policy-page access-instance-page ontology-term-page" data-graph-details={graphUri}>
        <section className="access-policy-editor access-policy-editor-sections" aria-label={`Graph ${label}`}>
          <InstanceHeader
            name={label}
            id={graphUri}
            badge={
              <>
                <span className="platform-users-badge access-policy-badge">Graph</span>
                {role && role !== 'unknown' ? <span className="platform-users-badge access-policy-badge">{role}</span> : null}
              </>
            }
            avatar={
              <div className="account-profile-avatar-wrapper ontology-term-avatar graph-details-avatar">
                <GraphStar size={28} aria-hidden />
              </div>
            }
          />
          <Card>
            <div className="account-profile-form-grid">
              {readOnlyText('graph-iri', 'IRI', graphUri)}
              {readOnlyText('graph-role', 'Role', role === 'unknown' ? '' : role)}
              {readOnlyText('graph-owner', 'Owner workspace', owner)}
              {target.scope === 'workspace' ? readOnlyText('graph-access', 'Access', access) : null}
              {readOnlyText('graph-triples', 'Triples', figure(k?.triples))}
              {readOnlyText('graph-individuals', 'Individuals', figure(k?.instances))}
              {readOnlyText('graph-named', 'Named individuals', figure(k?.named_individuals))}
              {readOnlyText('graph-classes', 'Classes', figure(k?.classes))}
              {readOnlyText('graph-predicates', 'Predicates', figure(k?.predicates))}
              {readOnlyText('graph-relations', 'Relationships', figure(k?.relations))}
              {readOnlyText('graph-literals', 'Literal values', figure(k?.literal_values))}
              {readOnlyText('graph-coverage', 'Label coverage', coverage)}
              {readOnlyText('graph-updated', 'Last Modified At', metrics?.updated_at?.slice(0, 10) || graph?.updated_at?.slice(0, 10) || '')}
              {readOnlyText('graph-computed', 'Counted At', (metrics?.computed_at || overview?.computed_at || '').slice(0, 16).replace('T', ' '))}
            </div>
          </Card>
        </section>
      </div>
    </article>
  );
}

/** The Individuals tab: the graph's individuals are read when it opens, not before. */
function IndividualsTab({
  target,
  graphUri,
  graphLabel,
  bucketOf,
  onOpen,
}: {
  target: KnowledgeGraphTarget;
  graphUri: string;
  graphLabel: string;
  bucketOf: (classUri: string) => BfoBucketDef;
  onOpen?: (uri: string) => void;
}) {
  const all = useGraphIndividuals(target, graphUri);
  // Past the first individuals, the search reads the whole graph on the server.
  const [typed, setTyped] = useState('');
  const [needle, setNeedle] = useState('');
  useEffect(() => {
    const id = window.setTimeout(() => setNeedle(typed.trim()), 350);
    return () => window.clearTimeout(id);
  }, [typed]);
  const found = useGraphIndividuals(target, graphUri, all.truncated && needle ? needle : null);
  const individuals = all.truncated && needle ? found : all;
  const records = useMemo(() => individualRecords(individuals.items, bucketOf, graphUri), [individuals.items, bucketOf, graphUri]);
  return (
    <GraphIndividualsDatabase
      workspaceId={target.scope === 'workspace' ? target.workspaceId : null}
      records={records}
      loading={individuals.loading}
      error={individuals.error}
      truncated={all.truncated}
      searchedServer={all.truncated && !!needle}
      onSearch={setTyped}
      onRetry={individuals.retry}
      exportName={`${graphLabel.replace(/[^\w-]+/g, '_')}_individuals`}
      onOpen={onOpen ? (record) => onOpen(record.uri) : undefined}
    />
  );
}

export function GraphTabsPage({
  target,
  graphUri,
  graph,
  classes,
  overview,
  overviewError,
  actions,
  query,
  onNavigate,
  onBack,
}: {
  target: KnowledgeGraphTarget;
  graphUri: string;
  graph?: ExplorerGraph;
  /** The catalog's classes, with their superclasses: the buckets of the individuals. */
  classes: ExplorerClass[];
  overview: ExplorerOverview | null;
  overviewError?: string | null;
  /** More controls beside the Overview's export (the platform: Browse and edit, Refresh). */
  actions?: ReactNode;
  query: string;
  onNavigate: (query: string) => void;
  onBack: () => void;
}) {
  const tab = graphTab(query);
  const workspaceId = target.scope === 'workspace' ? target.workspaceId : null;
  const { bucketOf } = useClassBuckets(workspaceId, classes);
  const label = graph?.label || localName(graphUri);
  const open = (next: GraphTab) => onNavigate(graphTabQuery(query, next));
  // The individual's page reads the workspace's routes: none on the platform.
  const openIndividual = workspaceId ? (uri: string, from: GraphTab) => onNavigate(individualPageQuery(query, uri, { from, graph: null })) : undefined;
  const kpis = graphOverviewKpis(overview);
  const labels = useMemo(() => new Map(classes.map((item) => [item.uri, item.label])), [classes]);
  // A class opens Explore seeded with its individuals; a BFO category its clusters.
  const exploreClass = (classUri: string) => onNavigate(explorerQuery(graphTabQuery(query, 'network'), { seedClass: classUri }));
  const openBucket = (bucketType: string) => onNavigate(explorerQuery(graphTabQuery(query, 'network'), { mode: 'clusters', within: bucketType }));

  let panel: ReactNode;
  if (tab === 'network')
    panel = (
      <GraphNetworkWorkspace
        key={graphUri}
        target={target}
        graphUri={graphUri}
        graphLabel={label}
        bucketOf={bucketOf}
        overview={overview}
        labels={labels}
        query={query}
        onNavigate={onNavigate}
        onOpenIndividual={openIndividual ? (uri) => openIndividual(uri, 'network') : undefined}
      />
    );
  else if (tab === 'individuals')
    panel = (
      <IndividualsTab
        target={target}
        graphUri={graphUri}
        graphLabel={label}
        bucketOf={bucketOf}
        onOpen={openIndividual ? (uri) => openIndividual(uri, 'individuals') : undefined}
      />
    );
  else if (tab === 'details') panel = <GraphDetails target={target} graphUri={graphUri} graph={graph} overview={overview} />;
  else
    panel = (
      <div className="ontology-page-panel graph-overview-panel">
        <div className="ontology-page-heading">
          <div className="ontology-page-heading-top">
            <GraphStar size={28} className="ontology-page-title-icon" aria-hidden />
            <h2 className="min-w-0 truncate text-lg font-semibold text-foreground">{label}</h2>
            {overview?.kpis?.triples != null ? (
              <span className="graph-composition-sum graph-heading-triples" title="Triples stored in this graph">
                {overview.kpis.triples.toLocaleString()} triples
              </span>
            ) : null}
            <span className="flex-1" />
            {graph?.role_label && graph.role_label !== 'unknown' ? (
              <span className="inline-flex shrink-0 items-center bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">{graph.role_label}</span>
            ) : null}
            {actions}
          </div>
          <p className="ontology-page-heading-description">{graphUri}</p>
        </div>
        {overviewError ? <Notice tone="error">{overviewError}</Notice> : null}
        <section className="ontology-page-kpis graph-page-kpis" aria-label="Graph KPIs">
          <div className="ontology-overview-kpis">
            {kpis.map((kpi) => (
              <div key={kpi.key} className="ontology-kind-kpi">
                <button type="button" className="ontology-kind-kpi-body" title={`${kpi.title} Open ${TABS.find((item) => item.id === kpi.tab)?.label}.`} onClick={() => open(kpi.tab)}>
                  <KpiCard className="ontology-kpi-card h-full" label={kpi.label} value={kpi.value} hint={kpi.note} />
                </button>
                <button type="button" className="ontology-open-view" aria-label={`Open ${TABS.find((item) => item.id === kpi.tab)?.label} for ${kpi.label}`} onClick={() => open(kpi.tab)}>
                  <ArrowRight size={12} aria-hidden />
                </button>
              </div>
            ))}
          </div>
        </section>
        {overview ? (
          <>
          <div className="graph-overview-knowledge">
            <section className="graph-overview-section" aria-label="Knowledge universe">
              <GraphKnowledgeUniverse
                target={target}
                graphUri={graphUri}
                overview={overview}
                labels={labels}
                bucketOf={bucketOf}
                onOpenClass={exploreClass}
                onOpenIndividual={(uri) => onNavigate(explorerQuery(graphTabQuery(query, 'network'), { focus: uri }))}
              />
            </section>
            <section className="graph-overview-composition" aria-label="Knowledge composition">
            <GraphKnowledgeComposition
              overview={overview}
              labels={labels}
              bucketOf={bucketOf}
              onOpenBucket={openBucket}
              onOpenClass={exploreClass}
              onOpenClusters={() => onNavigate(explorerQuery(graphTabQuery(query, 'network'), { mode: 'clusters' }))}
              onOpenIndividuals={() => open('individuals')}
              onOpenNetwork={() => open('network')}
            />
            </section>
          </div>
          </>
        ) : null}
      </div>
    );

  return (
    <div className="ontology-page ontology-page--detail graph-tabs-page">
      <div className="ontology-detail-chrome">
        <div className="ontology-detail-toolbar">
          <button type="button" className="access-policy-back shrink-0" data-action="back" onClick={onBack}>
            <ArrowLeft size={14} aria-hidden /> All Graphs
          </button>
          <button type="button" className="ontology-page-close shrink-0" aria-label="Close graph" onClick={onBack}>
            <X size={18} aria-hidden />
          </button>
        </div>
        <Tabs label="Graph views" items={TABS} value={tab} onChange={open} className="ontology-detail-tabs w-full min-w-0" />
      </div>
      <main className="ontology-page-body ontology-page-body--detail" aria-label={`Graph ${label}`}>
        {panel}
      </main>
    </div>
  );
}
