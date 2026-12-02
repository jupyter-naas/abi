'use client';

/**
 * One ontology, opened from the Ontology page: a back arrow, its KPIs (types, label /
 * definition / example coverage, breakdown by kind), then the tabs Types · Network · Details
 * (`ui/tabs`, the Orchestrations style). The tab lives in the route (`view`), so the View menu
 * opens the same tabs.
 */
import { useMemo, useState, type CSSProperties } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { PageHeader } from '@/components/ui/page-header';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import { SettingsBackButton } from '@/components/settings/settings-ui';
import { OntologyDictionaryEntry } from '@/components/shell/sidebar/ontology-dictionary-entry';
import { dashboardKindRoute, dashboardOntologies, dashboardRoute, isPseudoKind, type DashboardTile, type OntologyDeclaration } from '@/lib/ontology-dashboard';
import { dictionaryFilters, termRoute } from '@/lib/ontology-navigation';
import { termKey } from '@/lib/ontology-context';
import { buildTermGraph } from '@/lib/ontology-term-graph';
import { inspectorTerm } from '@/lib/ontology-node-inspector';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import {
  ontologyDetailTab, ontologyKpis, ontologyTabRoute, termRecords, termsKind,
  type OntologyFileMeta, type OntologyRecord, type OntologyTab,
} from '@/lib/ontology-page';
import { isCreatedOntology } from '@/lib/ontology-create';
import { CreatedOntologyActions } from './created-ontology-actions';
import { OntologyFileNetwork } from './ontology-file-network';
import { OntologyIconPicker } from './ontology-icon-picker';
import { OntologyNodeInspector } from './ontology-node-inspector';
import { OntologyTermsDatabase } from './ontology-terms-database';
import './ontology-dashboard.css';
import './ontology-page.css';

const number = (value: number) => value.toLocaleString();
const tint = (color: string) => ({ '--tile-color': color } as CSSProperties);
const TABS: TabItem<OntologyTab>[] = [
  { id: 'types', label: 'Types' },
  { id: 'network', label: 'Network' },
  { id: 'details', label: 'Details' },
];

export function OntologyDetailPage({ workspaceId, tile, record, meta, terms, ontologies, onReload }: {
  workspaceId: string | null;
  /** Undefined when the open ontology is not in the workspace or the sidebar's selection. */
  tile: DashboardTile | undefined;
  record: OntologyRecord | undefined;
  meta: OntologyFileMeta | undefined;
  /** Every term of the workspace (restrictions and the network reach past the file). */
  terms: DictionaryTerm[];
  ontologies: OntologyDeclaration[];
  onReload: () => void;
}) {
  const router = useRouter();
  const query = useSearchParams()?.toString() || '';
  const params = new URLSearchParams(query);
  const tab = ontologyDetailTab(query);
  const navigate = (next: URLSearchParams) => router.push(`?${next}`, { scroll: false });
  const back = () => navigate(dashboardRoute(query));
  const kpis = useMemo(() => tile ? ontologyKpis(tile, terms, ontologies) : null, [tile, terms, ontologies]);
  const kinds = dictionaryFilters(query);
  const dashboardType = params.get('dashboardType');
  const typed = termsKind(query);
  const records = useMemo(() => tile && kpis ? termRecords(typed, tile.terms, kpis.restrictions) : [],
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by the kind, not the object
    [tile, kpis, typed.kind, typed.kinds.join(',')]);
  const openTerm = (term: DictionaryTerm, network = false) => {
    const next = termRoute(query, term);
    if (network) { next.delete('dashboardFile'); next.set('view', 'network'); }
    navigate(next);
  };

  // The Network tab's inspector: a node picked in the network, else the open term.
  const [selection, setSelection] = useState<{ path: string; root: string; node: string } | null>(null);
  // The open term, until its inspector is closed.
  const [dismissed, setDismissed] = useState<string | null>(null);
  const openKey = params.get('term') && params.get('termType') ? `${params.get('termType')}:${params.get('term')}` : null;
  const current = selection?.path === tile?.path ? selection
    : openKey && openKey !== dismissed && tile && terms.some(term => termKey(term) === openKey) ? { path: tile.path, root: openKey, node: openKey } : null;
  const root = current ? terms.find(term => termKey(term) === current.root) : undefined;
  const graph = useMemo(() => root ? buildTermGraph(root, terms) : null, [root, terms]);
  const node = graph?.nodes.find(item => item.id === current?.node);
  const inspected = node ? inspectorTerm(node, terms) : undefined;

  const leading = <span className="ontology-page-leading">
    <SettingsBackButton label="Ontologies" onClick={back} />
    {tile && <OntologyIconPicker subject={tile} className="ontology-page-title-icon" />}
  </span>;

  if (!tile || !kpis) {
    return <div className="ontology-page"><div className="ontology-page-body">
      <PageHeader leading={leading} title="Ontology unavailable" description="This ontology is not in the workspace or in the sidebar's selection." />
    </div></div>;
  }

  let panel;
  if (tab === 'types') {
    panel = tile.failed ? <p className="ontology-dashboard-empty">This ontology could not be read. <button type="button" onClick={onReload}>Try again</button></p>
      : <OntologyTermsDatabase key={typed.kind} workspaceId={workspaceId} kind={typed.kind} records={records}
        emptyLabel={typed.kind === 'restriction' ? 'This ontology states no restrictions.' : tile.terms.length ? 'No types of the picked kind in this ontology.' : 'No types are declared in this ontology.'}
        onOpen={item => openTerm(item.term)} />;
  } else if (tab === 'network') {
    panel = tile.failed || !workspaceId ? <p className="ontology-dashboard-empty">This ontology could not be read. <button type="button" onClick={onReload}>Try again</button></p>
      : <div className="ontology-page-panel">
        <span className="ontology-page-section-note">BFO 7 buckets · classes and the restrictions this ontology states</span>
        <OntologyFileNetwork workspaceId={workspaceId} path={tile.path} fileTerms={tile.terms} restrictions={kpis.restrictions} terms={terms}
          selectedNodeId={current?.node ?? null}
          onSelect={id => setSelection(id && terms.some(term => termKey(term) === id) ? { path: tile.path, root: id, node: id } : null)} />
      </div>;
  } else if (params.get('term')) {
    // An open term: today's dictionary entry.
    panel = <div className="ontology-page-entry"><OntologyDictionaryEntry /></div>;
  } else {
    const declaration = dashboardOntologies(ontologies, [tile.path])[0];
    const facts: Array<[string, string]> = [
      ['IRI', declaration?.id || meta?.iri || ''],
      // A created ontology is a named graph, no file: Turtle on download or in the drive.
      isCreatedOntology(meta) ? ['File', `None: a named graph (${tile.path.split('/').pop()}.ttl to download)`]
        : ['File', tile.path.split('/').pop() || tile.path],
      ['Module', tile.moduleName],
      ['Source', record?.source || 'Module'],
      ['Description', tile.description || ''],
      ['Imports', (meta?.imports || []).join('\n')],
      ['License', meta?.license || ''],
      ['Contributors', (meta?.contributors || []).join(', ')],
      ['Date', meta?.date || ''],
    ];
    panel = <div className="ontology-page-panel">
      <dl className="ontology-page-facts" aria-label="Ontology details">
        {facts.map(([label, value]) => <div key={label} className="contents"><dt>{label}</dt>
          <dd className={value ? 'whitespace-pre-line' : 'text-muted-foreground'}>{value || '—'}</dd></div>)}
      </dl>
      <p className="ontology-page-section-note">Open a type in Types to read its dictionary entry here.</p>
    </div>;
  }

  return <div className="ontology-page">
    <main className="ontology-page-body" aria-label={`Ontology ${tile.name}`}>
      <PageHeader leading={leading} title={tile.name} description={tile.description || tile.moduleName}
        badge={`${number(kpis.total)} ${kpis.total === 1 ? 'type' : 'types'}`}
        actions={isCreatedOntology(meta) ? <CreatedOntologyActions path={tile.path} name={tile.name} /> : undefined} />
      <section className="ontology-page-kpis" aria-label="Ontology KPIs">
        <div className="ontology-dashboard-metrics ontology-dashboard-summary">
          <div className="ontology-dashboard-metric" title="RDF Types declared in this ontology, its owl:Ontology included. Each IRI and category counts once."><span>Unique Types</span><strong>{number(kpis.total)}</strong>
            <span className="ontology-dashboard-metric-note" title={tile.path}>{tile.path.split('/').pop()}</span></div>
          {kpis.metrics.map(metric => <div key={metric.key} className="ontology-dashboard-metric" title={`Share of its RDF Types with a non-empty ${metric.predicate} literal in this ontology.`}>
            <span>{metric.label}</span>
            <strong>{metric.ratio === null ? '—' : metric.ratio.toLocaleString(undefined, { style: 'percent', maximumFractionDigits: 1 })}</strong>
            <span className="ontology-dashboard-metric-note">{number(metric.present)} with · {number(metric.missing)} missing</span>
          </div>)}
        </div>
        <div className="ontology-dashboard-metrics" aria-label="Breakdown by types" style={{ '--ontology-kpi-columns': kpis.breakdown.length } as CSSProperties}>
          {kpis.breakdown.map(item => <button type="button" key={item.type} className="ontology-dashboard-metric" style={tint(item.color)}
            aria-pressed={isPseudoKind(item.type) ? dashboardType === item.type : !(dashboardType && isPseudoKind(dashboardType)) && (kinds as string[]).includes(item.type)}
            onClick={() => navigate(dashboardKindRoute(query, item.type))}
            title={item.type === 'restriction' ? 'Distinct owl:Restriction statements (class, property, filler) made in this ontology, including on classes declared elsewhere.' : `List its ${item.label} types`}>
            <span>{item.label}</span><strong>{number(item.count)}</strong><span className="ontology-dashboard-metric-symbol" aria-hidden="true">{item.symbol}</span>
          </button>)}
        </div>
      </section>
      <Tabs label="Ontology views" items={TABS} value={tab} onChange={next => navigate(ontologyTabRoute(query, next))} />
      {panel}
    </main>
    {tab === 'network' && node && graph && <OntologyNodeInspector node={node} nodes={graph.nodes} edges={graph.edges} terms={terms}
      onClose={() => { setSelection(null); setDismissed(openKey); }} onSelect={id => setSelection(prev => prev ? { ...prev, node: id } : current ? { ...current, node: id } : null)}
      onOpenFullPage={term => openTerm(term)} onExplore={inspected ? () => openTerm(inspected, true) : undefined} exploreLabel="Explore network" />}
  </div>;
}
