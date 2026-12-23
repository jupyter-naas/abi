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
import { useFormatter, useTranslations } from 'next-intl';
import { ArrowLeft, GraphStar, LayoutGrid, Table2, X } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { Notice } from '@/components/ui/notice';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import { useClassBuckets } from '@/hooks/use-class-buckets';
import { useText } from '@/i18n/message';
import { dateTime, mediumDate } from '@/i18n/format';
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
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import '@/app/account/profile/profile.css';
import '@/components/access/policies/policies.css';
import '@/components/ontology/ontology-dashboard.css';
import '@/components/ontology/ontology-page.css';
import '@/components/shell/sidebar/ontology-dictionary-entry.css';
import './graph-explorer.css';

function LoadingUniverse() {
  const t = useTranslations('graph.graphTabsPage');
  return <p className="ontology-dashboard-empty">{t('loadingUniverse')}</p>;
}

/** The 3D view loads with its own code (three.js), once the Overview shows it. */
const GraphKnowledgeUniverse = dynamic(() => import('./graph-knowledge-universe'), {
  ssr: false,
  loading: () => <LoadingUniverse />,
});
const localName = (uri: string) => uri.split(/[#/]/).filter(Boolean).pop() || uri;

/** The figures shown as badges beside a graph's name: what it stores and how many individuals. */
export function graphHeadingBadges(data: ExplorerOverview | null) {
  const k = data?.kpis;
  return [
    { key: 'triples' as const, value: k?.triples },
    { key: 'instances' as const, value: k?.instances },
  ].filter((badge): badge is { key: 'triples' | 'instances'; value: number } => badge.value != null);
}

function readOnlyText(id: string, label: string, value: string, placeholder: string, multiline = false) {
  const shared = {
    id,
    value,
    readOnly: true,
    'aria-readonly': true as const,
    placeholder,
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
  const t = useTranslations('graph.graphTabsPage');
  const tc = useTranslations('common');
  const format = useFormatter();
  const empty = tc('notSpecified');
  const field = (id: string, label: string, value: string) => readOnlyText(id, label, value, empty);
  const metrics = overview?.graph_metrics?.find((item) => item.uri === graphUri);
  const k = overview?.kpis;
  const owner = metrics?.owner_workspace_id
    ? target.scope === 'workspace' && metrics.owner_workspace_id === target.workspaceId
      ? tc('thisWorkspace')
      : metrics.owner_workspace_name || t('otherWorkspace')
    : '';
  const access = target.scope !== 'workspace' ? '' : (graph?.can_write ?? metrics?.can_write) ? tc('readAndWrite') : tc('readOnly');
  const role = graph?.role_label || metrics?.role_label || '';
  const coverage = k?.instances && k.labeled_instances != null ? format.number(k.labeled_instances / k.instances, { style: 'percent', maximumFractionDigits: 0 }) : '';
  const label = graph?.label || metrics?.label || localName(graphUri);
  const figure = (value: number | null | undefined) => (value == null ? '' : format.number(value));
  const updated = metrics?.updated_at || graph?.updated_at || '';
  const computed = metrics?.computed_at || overview?.computed_at || '';
  return (
    <article className="min-w-0 flex-1" aria-label={label}>
      <div className="access-policy-page access-instance-page ontology-term-page" data-graph-details={graphUri}>
        <section className="access-policy-editor access-policy-editor-sections" aria-label={t('graphLabel', { name: label })}>
          <Card>
            <div className="account-profile-form-grid">
              {field('graph-iri', t('fields.iri'), graphUri)}
              {target.scope === 'workspace' ? field('graph-logo', 'logo', logo?.logo ?? '') : null}
              {target.scope === 'workspace' ? field('graph-logo-path', 'logo_path', logo?.logo_path ?? '') : null}
              {field('graph-role', tc('role'), role === 'unknown' ? '' : role)}
              {field('graph-owner', t('fields.owner'), owner)}
              {target.scope === 'workspace' ? field('graph-access', tc('access'), access) : null}
              {field('graph-triples', t('fields.triples'), figure(k?.triples))}
              {field('graph-individuals', tc('instances'), figure(k?.instances))}
              {field('graph-named', t('fields.named'), figure(k?.named_individuals))}
              {field('graph-classes', tc('classes'), figure(k?.classes))}
              {field('graph-predicates', t('fields.predicates'), figure(k?.predicates))}
              {field('graph-relations', t('fields.relations'), figure(k?.relations))}
              {field('graph-literals', t('fields.literals'), figure(k?.literal_values))}
              {field('graph-coverage', t('fields.coverage'), coverage)}
              {field('graph-updated', t('fields.updated'), updated ? mediumDate(format, updated) : '')}
              {field('graph-computed', t('fields.computed'), computed ? dateTime(format, computed) : '')}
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
  const t = useTranslations('graph.graphTabsPage');
  const tCommon = useTranslations('common');
  const text = useText();
  const tabs = useMemo<TabItem<GraphTab>[]>(() => GRAPH_TABS.map((item) => ({ ...item, label: text(item.label) })), [text]);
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
      tab={{ id: item.id, label: text(item.label), icon: MODE_ICONS[item.id], title: text(item.description), badge: item.planned, onSelect: () => showView(item.id) }}
    />
  ));
  const databaseTabs: BarTab[] = [
    { id: 'table', label: tCommon('table'), icon: Table2, onSelect: () => showView('table') },
    { id: 'gallery', label: tCommon('gallery'), icon: LayoutGrid, onSelect: () => showView('gallery') },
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
        <h2 dir="auto" className="min-w-0 truncate text-lg font-semibold text-foreground own-direction">{label}</h2>
        {graphHeadingBadges(overview).map((badge) => (
          <span key={badge.key} className="graph-composition-sum graph-heading-badge" title={t(`badges.${badge.key}.title`)}>
            {t(`badges.${badge.key}.value`, { count: badge.value })}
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
            <section className="graph-overview-section" aria-label={t('knowledgeUniverse')}>
              <GraphKnowledgeUniverse overview={overview} labels={labels} bucketOf={bucketOf} onOpenClass={exploreClass} />
            </section>
            <section className="graph-overview-composition" aria-label={t('knowledgeComposition')}>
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
            <ArrowLeft size={14} aria-hidden /> {t('allGraphs')}
          </button>
          <button type="button" className="ontology-page-close shrink-0" aria-label={t('close')} onClick={onBack}>
            <X size={18} aria-hidden />
          </button>
        </div>
        {heading}
        <Tabs label={t('views.label')} items={tabs} value={tab} onChange={open} className="ontology-detail-tabs w-full min-w-0" />
      </div>
      <main className="ontology-page-body ontology-page-body--detail" aria-label={t('graphLabel', { name: label })}>
        {panel}
      </main>
    </div>
  );
}
