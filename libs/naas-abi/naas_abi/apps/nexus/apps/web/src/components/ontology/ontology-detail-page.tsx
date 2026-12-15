'use client';

/**
 * One ontology opened from the Ontology page (`dashboardFile`): back, then tabs
 * (Overview · Hierarchy · Types · Network · Details). A term is a separate page.
 */
import dynamic from 'next/dynamic';
import { useCallback, useMemo, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { ArrowLeft, X } from 'lucide-react';
import { KpiCard } from '@/components/ui/kpi-card';
import '@/app/organizations/[orgId]/settings/components/org-settings-components.css';
import { Tabs, type TabItem } from '@/components/ui/tabs';
import {
  dashboardKindRoute,
  dashboardOntologies,
  dashboardRoute,
  isPseudoKind,
  type DashboardTile,
  type OntologyDeclaration,
} from '@/lib/ontology-dashboard';
import { dictionaryFilters, termRoute } from '@/lib/ontology-navigation';
import { termKey } from '@/lib/ontology-context';
import { buildTermGraph } from '@/lib/ontology-term-graph';
import { inspectorTerm } from '@/lib/ontology-node-inspector';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import {
  ontologyDetailTab,
  ontologyKpis,
  ontologyTabRoute,
  termPageRoute,
  termRecords,
  termsKind,
  type OntologyFileMeta,
  type OntologyRecord,
  type OntologyTab,
} from '@/lib/ontology-page';
import { isCreatedOntology } from '@/lib/ontology-create';
import { CreatedOntologyActions } from './created-ontology-actions';
import { OntologyFileNetwork } from './ontology-file-network';
import { OntologyHierarchyQuality } from './ontology-hierarchy-quality';
import { OntologyIconPicker } from './ontology-icon-picker';
import { OntologyMetadataCoverage } from './ontology-metadata-coverage';
import { OntologyNodeInspector } from './ontology-node-inspector';
import { OntologyTermsDatabase } from './ontology-terms-database';
import '@/components/access/policies/policies.css';
import './ontology-dashboard.css';
import './ontology-page.css';

const OntologyClassHierarchyFlow = dynamic(
  () => import('./ontology-class-hierarchy-flow').then((mod) => mod.OntologyClassHierarchyFlow),
  { ssr: false, loading: () => <p className="text-sm text-muted-foreground">Loading class hierarchy…</p> },
);

const number = (value: number) => value.toLocaleString();

const TABS: TabItem<OntologyTab>[] = [
  { id: 'overview', label: 'Overview' },
  { id: 'hierarchy', label: 'Hierarchy' },
  { id: 'types', label: 'Types' },
  { id: 'network', label: 'Network' },
  { id: 'details', label: 'Details' },
];

function OntologyDetailChrome({
  tab,
  query,
  navigate,
  back,
  showTabs = true,
}: {
  tab: OntologyTab;
  query: string;
  navigate: (next: URLSearchParams) => void;
  back: () => void;
  showTabs?: boolean;
}) {
  return (
    <div className="ontology-detail-chrome">
      <div className="ontology-detail-toolbar">
        <button type="button" className="access-policy-back shrink-0" data-action="back" onClick={back}>
          <ArrowLeft size={14} aria-hidden /> All Ontologies
        </button>
        <button type="button" className="ontology-page-close shrink-0" aria-label="Close ontology" onClick={back}>
          <X size={18} aria-hidden />
        </button>
      </div>
      {showTabs && (
        <Tabs
          label="Ontology views"
          items={TABS}
          value={tab}
          onChange={(next) => navigate(ontologyTabRoute(query, next))}
          className="ontology-detail-tabs w-full min-w-0"
        />
      )}
    </div>
  );
}

export function OntologyDetailPage({
  workspaceId,
  tile,
  record,
  meta,
  terms,
  ontologies,
  onReload,
}: {
  workspaceId: string | null;
  tile: DashboardTile | undefined;
  record: OntologyRecord | undefined;
  meta: OntologyFileMeta | undefined;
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
  const kpis = useMemo(() => (tile ? ontologyKpis(tile, terms, ontologies) : null), [tile, terms, ontologies]);
  const kinds = dictionaryFilters(query);
  const dashboardType = params.get('dashboardType');
  const typed = termsKind(query);
  const records = useMemo(
    () => (tile && kpis ? termRecords(typed, tile.terms, kpis.restrictions) : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by the kind, not the object
    [tile, kpis, typed.kind, typed.kinds.join(',')],
  );

  const openTerm = useCallback((term: DictionaryTerm, network = false) => {
    const next = network ? termRoute(query, term) : termPageRoute(query, term);
    if (network) {
      next.delete('dashboardFile');
      next.delete('from');
      next.set('view', 'network');
    }
    navigate(next);
  }, [navigate, query]);

  const [selection, setSelection] = useState<{ path: string; root: string; node: string } | null>(null);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const openKey = params.get('term') && params.get('termType') ? `${params.get('termType')}:${params.get('term')}` : null;
  const current = selection?.path === tile?.path ? selection
    : openKey && openKey !== dismissed && tile && terms.some((term) => termKey(term) === openKey)
      ? { path: tile.path, root: openKey, node: openKey }
      : null;
  const root = current ? terms.find((term) => termKey(term) === current.root) : undefined;
  const graph = useMemo(() => (root ? buildTermGraph(root, terms) : null), [root, terms]);
  const node = graph?.nodes.find((item) => item.id === current?.node);
  const inspected = node ? inspectorTerm(node, terms) : undefined;

  if (!tile || !kpis) {
    return (
      <div className="ontology-page ontology-page--detail">
        <OntologyDetailChrome tab={tab} query={query} navigate={navigate} back={back} showTabs={false} />
        <main className="ontology-page-body ontology-page-body--detail">
          <p className="text-sm text-muted-foreground">This ontology is not in the workspace or in the sidebar&apos;s selection.</p>
        </main>
      </div>
    );
  }

  const kpisPanel = (
    <section className="ontology-page-kpis" aria-label="Ontology KPIs">
      <div className="ontology-overview-kpis">
        {kpis.figures.map((figure) => {
          const pressed = isPseudoKind(figure.type)
            ? dashboardType === figure.type
            : !(dashboardType && isPseudoKind(dashboardType)) && (kinds as string[]).includes(figure.type);
          return (
            <button
              type="button"
              key={figure.type}
              className="ontology-kind-kpi"
              aria-pressed={pressed}
              onClick={() => {
                const next = dashboardKindRoute(query, figure.type);
                next.set('view', 'types');
                navigate(next);
              }}
              title={
                figure.type === 'restriction'
                  ? 'Distinct owl:Restriction statements made in this ontology.'
                  : `Filter the sidebar and open Types for ${figure.label}`
              }
            >
              <KpiCard className="ontology-kpi-card h-full" label={figure.label} value={number(figure.count)} />
            </button>
          );
        })}
      </div>
      <OntologyMetadataCoverage figures={kpis.figures} />
    </section>
  );

  let panel;
  const ontologyTitle = (
    <div className="ontology-page-heading">
      <div className="ontology-page-heading-top">
        <OntologyIconPicker subject={tile} className="ontology-page-title-icon" />
        <h2 className="min-w-0 flex-1 truncate text-lg font-semibold text-foreground">{tile.name}</h2>
        <div className="flex shrink-0 items-center gap-2">
          {isCreatedOntology(meta) ? <CreatedOntologyActions path={tile.path} name={tile.name} /> : null}
          <button
            type="button"
            className="org-settings-primary-button"
            data-action="save-ontology"
            disabled
            title="Saving this ontology is not available yet"
          >
            Save
          </button>
        </div>
      </div>
      <p className="ontology-page-heading-description">{tile.description || tile.moduleName}</p>
    </div>
  );

  if (tab === 'overview') {
    panel = (
      <div className="ontology-page-panel">
        {ontologyTitle}
        {kpisPanel}
        <OntologyHierarchyQuality terms={tile.terms} allTerms={terms} path={tile.path} onOpen={openTerm} />
      </div>
    );
  } else if (tab === 'hierarchy') {
    panel = tile.failed ? (
      <p className="ontology-dashboard-empty">
        This ontology could not be read. <button type="button" onClick={onReload}>Try again</button>
      </p>
    ) : (
      <div className="ontology-hierarchy-panel">
        <OntologyClassHierarchyFlow terms={tile.terms} onOpen={(term) => openTerm(term)} />
      </div>
    );
  } else if (tab === 'types') {
    panel = tile.failed ? (
      <p className="ontology-dashboard-empty">
        This ontology could not be read. <button type="button" onClick={onReload}>Try again</button>
      </p>
    ) : (
      <OntologyTermsDatabase
        key={typed.kind}
        workspaceId={workspaceId}
        kind={typed.kind}
        records={records}
        emptyLabel={
          typed.kind === 'restriction'
            ? 'This ontology states no restrictions.'
            : tile.terms.length
              ? 'No types of the picked kind in this ontology.'
              : 'No types are declared in this ontology.'
        }
        onOpen={(item) => openTerm(item.term)}
      />
    );
  } else if (tab === 'network') {
    panel = tile.failed || !workspaceId ? (
      <p className="ontology-dashboard-empty">
        This ontology could not be read. <button type="button" onClick={onReload}>Try again</button>
      </p>
    ) : (
      <div className="ontology-page-panel">
        <span className="ontology-page-section-note">BFO 7 buckets · classes and the restrictions this ontology states</span>
        <OntologyFileNetwork
          workspaceId={workspaceId}
          path={tile.path}
          fileTerms={tile.terms}
          restrictions={kpis.restrictions}
          terms={terms}
          selectedNodeId={current?.node ?? null}
          onSelect={(id) => setSelection(id && terms.some((term) => termKey(term) === id) ? { path: tile.path, root: id, node: id } : null)}
        />
      </div>
    );
  } else {
    const declaration = dashboardOntologies(ontologies, [tile.path])[0];
    const facts: Array<[string, string]> = [
      ['IRI', declaration?.id || meta?.iri || ''],
      isCreatedOntology(meta)
        ? ['File', `None: a named graph (${tile.path.split('/').pop()}.ttl to download)`]
        : ['File', tile.path.split('/').pop() || tile.path],
      ['Module', tile.moduleName],
      ['Source', record?.source || 'Module'],
      ['Description', tile.description || ''],
      ['Imports', (meta?.imports || []).join('\n')],
      ['License', meta?.license || ''],
      ['Contributors', (meta?.contributors || []).join(', ')],
      ['Date', meta?.date || ''],
    ];
    panel = (
      <div className="ontology-page-panel">
        <dl className="ontology-page-facts" aria-label="Ontology details">
          {facts.map(([label, value]) => (
            <div key={label} className="contents">
              <dt>{label}</dt>
              <dd className={value ? 'whitespace-pre-line' : 'text-muted-foreground'}>{value || '—'}</dd>
            </div>
          ))}
        </dl>
        <p className="ontology-page-section-note">Open a type in Types to read its dictionary entry here.</p>
      </div>
    );
  }

  return (
    <div className="ontology-page ontology-page--detail">
      <OntologyDetailChrome tab={tab} query={query} navigate={navigate} back={back} />
      <main className="ontology-page-body ontology-page-body--detail" aria-label={`Ontology ${tile.name}`}>
        {panel}
      </main>
      {tab === 'network' && node && graph && (
        <OntologyNodeInspector
          node={node}
          nodes={graph.nodes}
          edges={graph.edges}
          terms={terms}
          onClose={() => { setSelection(null); setDismissed(openKey); }}
          onSelect={(id) => setSelection((prev) => (prev ? { ...prev, node: id } : current ? { ...current, node: id } : null))}
          onOpenFullPage={(term) => openTerm(term)}
          onExplore={inspected ? () => openTerm(inspected, true) : undefined}
          exploreLabel="Explore network"
        />
      )}
    </div>
  );
}