'use client';

/**
 * One graph opened from the Knowledge graph, laid out as an ontology opened from the Ontology
 * page (`ontology-detail-page`): back to the graphs and close, then the tabs
 *
 *   Overview     its title, its Triples · Individuals · Relationships · Classes, its knowledge universe
 *                and its composition (BFO buckets, classes, relation types)
 *   Individuals  one bar of views over its individuals: the graph's (Explore · Clusters · Paths ·
 *                Timeline), then the database's (Table · Gallery, as an ontology's Terms, with Export)
 *   Details      the graph's own fields, as an ontology's Details
 *
 * An individual opens its own page (`graph-individual-page`).
 */
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import dynamic from 'next/dynamic';
import { ArrowLeft, GraphStar, LayoutGrid, Table2, X } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { Notice } from '@/components/ui/notice';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import { useClassBuckets } from '@/hooks/use-class-buckets';
import type { BfoBucketDef } from '@/lib/bfo-buckets';
import { explorerQuery, type ExplorerClass, type ExplorerGraph, type ExplorerOverview, type KnowledgeGraphTarget } from '@/lib/graph-explorer';
import {
  GRAPH_TABS,
  graphTab,
  graphTabQuery,
  individualPageQuery,
  individualRecords,
  individualsView,
  type GraphTab,
  type IndividualsView,
} from '@/lib/graph-explorer-page';
import { SHOWN_EXPLORATION_MODES } from '@/lib/graph-exploration';
import { GraphIndividualsDatabase, useGraphIndividuals } from './graph-individuals-database';
import { GraphKnowledgeComposition } from './graph-knowledge-composition';
import { BarTabButton, MODE_ICONS, type BarTab } from './graph-network-bar';
import { GraphNetworkWorkspace } from './graph-network-workspace';
import { GraphLogo, useGraphLogo, type GraphLogoValue } from './graph-logo';
import { GraphRecountButton } from './graph-recount-button';
import { formatCount } from './graphs-database';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/account/profile/profile.css';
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

/** The figures shown as badges beside a graph's name: what it stores and how many individuals. */
export function graphHeadingBadges(data: ExplorerOverview | null) {
  const k = data?.kpis;
  return [
    { key: 'triples', value: k?.triples, unit: 'triples', title: 'Stored triples of this named graph.' },
    { key: 'instances', value: k?.instances, unit: 'instances', title: 'Distinct typed IRIs in this graph, each counted once. Schema declarations and blank nodes are excluded.' },
  ].filter((badge): badge is { key: string; value: number; unit: string; title: string } => badge.value != null);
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

/** The graph's Details, as an ontology's: its fields, read only (the heading above the tabs names it). */
function GraphDetails({
  target,
  graphUri,
  graph,
  overview,
  logo,
}: {
  target: KnowledgeGraphTarget;
  graphUri: string;
  graph?: ExplorerGraph;
  overview: ExplorerOverview | null;
  /** Its logo's data properties (a URL, a storage path), changed from its heading. */
  logo?: GraphLogoValue | null;
}) {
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
          <Card>
            <div className="account-profile-form-grid">
              {readOnlyText('graph-iri', 'IRI', graphUri)}
              {target.scope === 'workspace' ? readOnlyText('graph-logo', 'logo', logo?.logo ?? '') : null}
              {target.scope === 'workspace' ? readOnlyText('graph-logo-path', 'logo_path', logo?.logo_path ?? '') : null}
              {readOnlyText('graph-role', 'Role', role === 'unknown' ? '' : role)}
              {readOnlyText('graph-owner', 'Owner workspace', owner)}
              {target.scope === 'workspace' ? readOnlyText('graph-access', 'Access', access) : null}
              {readOnlyText('graph-triples', 'Triples', figure(k?.triples))}
              {readOnlyText('graph-individuals', 'Instances', figure(k?.instances))}
              {readOnlyText('graph-named', 'Named instances', figure(k?.named_individuals))}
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
  leadingTabs,
  viewType,
  onViewType,
}: {
  target: KnowledgeGraphTarget;
  graphUri: string;
  graphLabel: string;
  bucketOf: (classUri: string) => BfoBucketDef;
  onOpen?: (uri: string) => void;
  leadingTabs?: ReactNode;
  viewType: 'table' | 'gallery';
  onViewType: (type: 'table' | 'gallery') => void;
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
      exportName={`${graphLabel.replace(/[^\w-]+/g, '_')}_instances`}
      onOpen={onOpen ? (record) => onOpen(record.uri) : undefined}
      leadingTabs={leadingTabs}
      viewType={viewType}
      onViewType={onViewType}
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
  const logo = useGraphLogo(workspaceId, graphUri);
  const open = (next: GraphTab) => onNavigate(graphTabQuery(query, next));
  // The individual's page reads the workspace's routes: none on the platform.
  const openIndividual = workspaceId ? (uri: string, from: GraphTab) => onNavigate(individualPageQuery(query, uri, { from, graph: null })) : undefined;
  const labels = useMemo(() => new Map(classes.map((item) => [item.uri, item.label])), [classes]);
  // A class opens Explore seeded with its individuals; a BFO category its clusters.
  const exploreClass = (classUri: string) => onNavigate(explorerQuery(graphTabQuery(query, 'individuals'), { seedClass: classUri }));
  // Individuals open Explore seeded with them: one is centred, with its neighbours.
  const exploreIndividuals = (uris: string[]) => onNavigate(explorerQuery(graphTabQuery(query, 'individuals'), { focus: uris, seedClass: null, mode: null }));
  const openBucket = (bucketType: string) => onNavigate(explorerQuery(graphTabQuery(query, 'individuals'), { mode: 'clusters', within: bucketType }));
  // The Individuals tab's views: the graph's, then the database's, in one bar.
  const view: IndividualsView = individualsView(query);
  const showView = (next: IndividualsView) =>
    onNavigate(explorerQuery(query, { mode: next === 'explore' ? null : next, seedClass: null, seedBucket: null, focus: null, within: null }));
  const graphTabs = SHOWN_EXPLORATION_MODES.map((item, index) => (
    <BarTabButton
      key={item.id}
      first={index === 0}
      tab={{ id: item.id, label: item.label, icon: MODE_ICONS[item.id], title: item.description, badge: item.planned, onSelect: () => showView(item.id) }}
    />
  ));
  const databaseTabs: BarTab[] = [
    { id: 'table', label: 'Table', icon: Table2, onSelect: () => showView('table') },
    { id: 'gallery', label: 'Gallery', icon: LayoutGrid, onSelect: () => showView('gallery') },
  ];

  // The graph's heading, above the tabs on every tab (as an ontology's).
  const heading = (
    <div className="ontology-page-heading">
      <div className="ontology-page-heading-top">
        {workspaceId ? (
          <GraphLogo workspaceId={workspaceId} label={label} canWrite={graph?.can_write === true} logo={logo} />
        ) : (
          <GraphStar size={28} className="ontology-page-title-icon" aria-hidden />
        )}
        <h2 className="min-w-0 truncate text-lg font-semibold text-foreground">{label}</h2>
        {graphHeadingBadges(overview).map((badge) => (
          <span key={badge.key} className="graph-composition-sum graph-heading-badge" title={badge.title}>
            {badge.value.toLocaleString()} {badge.unit}
          </span>
        ))}
        <span className="flex-1" />
        {graph?.role_label && graph.role_label !== 'unknown' ? (
          <span className="inline-flex shrink-0 items-center bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">{graph.role_label}</span>
        ) : null}
        <GraphRecountButton target={target} graphUri={graphUri} />
        {actions}
      </div>
      <p className="ontology-page-heading-description">{graphUri}</p>
    </div>
  );

  let panel: ReactNode;
  if (tab === 'individuals' && view !== 'table' && view !== 'gallery')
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
        onOpenIndividual={openIndividual ? (uri) => openIndividual(uri, 'individuals') : undefined}
        extraTabs={databaseTabs}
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
        leadingTabs={graphTabs}
        viewType={view === 'gallery' ? 'gallery' : 'table'}
        onViewType={showView}
      />
    );
  else if (tab === 'details') panel = <GraphDetails target={target} graphUri={graphUri} graph={graph} overview={overview} logo={logo.logo} />;
  else
    panel = (
      <div className="ontology-page-panel graph-overview-panel">
        {overviewError ? <Notice tone="error">{overviewError}</Notice> : null}
        {overview ? (
          <>
          <div className="graph-overview-knowledge">
            <section className="graph-overview-section" aria-label="Knowledge universe">
              <GraphKnowledgeUniverse overview={overview} labels={labels} bucketOf={bucketOf} onOpenClass={exploreClass} />
            </section>
            <section className="graph-overview-composition" aria-label="Knowledge composition">
            <GraphKnowledgeComposition
              target={target}
              graphUri={graphUri}
              overview={overview}
              labels={labels}
              bucketOf={bucketOf}
              onOpenBucket={openBucket}
              onOpenClass={exploreClass}
              onOpenClusters={() => onNavigate(explorerQuery(graphTabQuery(query, 'individuals'), { mode: 'clusters' }))}
              onOpenIndividuals={() => onNavigate(explorerQuery(graphTabQuery(query, 'individuals'), { mode: 'table' }))}
              onOpenNetwork={() => open('individuals')}
              onExploreIndividuals={exploreIndividuals}
              onOpenIndividual={openIndividual ? (uri) => openIndividual(uri, 'overview') : undefined}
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
        {heading}
        <Tabs label="Graph views" items={TABS} value={tab} onChange={open} className="ontology-detail-tabs w-full min-w-0" />
      </div>
      <main className="ontology-page-body ontology-page-body--detail" aria-label={`Graph ${label}`}>
        {panel}
      </main>
    </div>
  );
}
