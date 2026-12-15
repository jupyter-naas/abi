'use client';

/**
 * The Ontology page, Datasets-style (#1719). Without an open ontology: the header (title,
 * subtitle, "N ontologies" after the sidebar's filters, "New ontology" when the page gives
 * one), the figures of the ontologies listed (KPIs), then the ontologies as a database. With
 * one (`dashboardFile`): its detail page.
 */
import { useMemo } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { BookOpen, Boxes, Link2, Loader2, Plus, Shapes } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { KpiCard } from '@/components/ui/kpi-card';
import { PageHeader } from '@/components/ui/page-header';
import { useWorkspaceStore } from '@/stores/workspace';
import { useOntologyStore } from '@/stores/ontology';
import { useOntologyDictionaryStore } from '@/stores/ontology-dictionary';
import { DASHBOARD_KINDS, buildOntologyDashboard, dashboardOntologies, dashboardRestrictions, dashboardRoute, isPseudoKind } from '@/lib/ontology-dashboard';
import { systemOntologyPaths } from '@/lib/ontology-system-filter';
import { dictionaryFiles } from '@/lib/ontology-file-filter';
import { dictionaryFilters, ontologyBrowser } from '@/lib/ontology-navigation';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { oldestComputedAt, ontologiesBadge, ontologiesKpis, ontologyRecords, type OntologyRecord } from '@/lib/ontology-page';
import { computedNote } from '@/lib/computed-at';
import { OntologiesDatabase } from './ontologies-database';
import { OntologyDetailPage } from './ontology-detail-page';
import { useOntologyInventory } from './use-ontology-inventory';
import './ontology-dashboard.css';
import './ontology-page.css';

const EMPTY_TERMS: DictionaryTerm[] = [];
const number = (value: number) => value.toLocaleString();

export function OntologyOverview({ onNewOntology }: {
  /** Given, "New ontology" shows at the top right (S4, #1718); hidden until then. */
  onNewOntology?: () => void;
}) {
  const router = useRouter();
  const query = useSearchParams()?.toString() || '';
  const params = new URLSearchParams(query);
  const workspaceId = useWorkspaceStore(state => state.currentWorkspaceId);
  const revision = useOntologyStore(state => state.graphRefreshTrigger);
  const dictionary = useOntologyDictionaryStore();
  const { inventory, reload: reloadInventory } = useOntologyInventory(workspaceId, revision);
  const loaded = dictionary.workspaceId === workspaceId;
  const workspaceTerms = loaded ? dictionary.terms : EMPTY_TERMS;
  const ontologies = useMemo(() => (loaded ? dictionary.ontologies || [] : []), [loaded, dictionary.ontologies]);
  const failedPaths = useMemo(() => (loaded ? dictionary.errors.map(error => error.path) : []), [loaded, dictionary.errors]);
  const tiles = useMemo(() => buildOntologyDashboard(inventory?.files || [], workspaceTerms, failedPaths), [inventory, workspaceTerms, failedPaths]);
  const systemPaths = useMemo(() => systemOntologyPaths(workspaceTerms, query), [workspaceTerms, query]);
  const fileFilters = ontologyBrowser(query) === 'files' && params.get('ontology') ? [params.get('ontology')!] : dictionaryFiles(query);
  const fileKey = fileFilters.join('\n');
  const scopedTiles = useMemo(() => tiles.filter(tile => (systemPaths === null || systemPaths.has(tile.path)) && (!fileFilters.length || fileFilters.includes(tile.path))),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyed by the paths, not the array identity
    [tiles, systemPaths, fileKey]);
  const records = useMemo(() => ontologyRecords(scopedTiles, workspaceTerms, ontologies, inventory?.meta), [scopedTiles, workspaceTerms, ontologies, inventory]);
  const restrictionCounts = useMemo(() => new Map(scopedTiles.map(tile => [tile.path, dashboardRestrictions(workspaceTerms, [tile.path]).length])), [scopedTiles, workspaceTerms]);

  // The sidebar's type picker (or a breakdown's pseudo kind) narrows the ontologies to those with that type.
  const kinds = dictionaryFilters(query);
  const dashboardType = params.get('dashboardType');
  const kind = dashboardType && isPseudoKind(dashboardType) ? dashboardType : !kinds.length ? 'all' : kinds.length === 1 ? kinds[0] : 'multiple';
  const kindLabel = DASHBOARD_KINDS.find(item => item.type === kind)?.label;
  const countOf = (record: OntologyRecord) => kind === 'ontology' ? dashboardOntologies(ontologies, [record.path]).length
    : kind === 'restriction' ? restrictionCounts.get(record.path) || 0
    : kind === 'all' ? record.tile.terms.length : record.tile.terms.filter(term => kinds.includes(term.type)).length;
  const shown = kind === 'all' ? records : records.filter(record => record.failed || countOf(record) > 0);
  const countLabel = (record: OntologyRecord) => `${number(countOf(record))} ${kind === 'all' || kind === 'multiple' ? 'types' : kindLabel?.toLowerCase()}`;

  const filePath = params.get('dashboardFile');
  const reload = () => { reloadInventory(); if (workspaceId) void dictionary.load(workspaceId, revision, true); };

  if (!inventory || inventory.loading || dictionary.loading || !loaded) {
    return <div className="ontology-dashboard-state" role="status"><Loader2 size={16} className="animate-spin" />Loading ontologies…</div>;
  }
  if (inventory.error || dictionary.error) {
    return <div className="ontology-dashboard-state" role="alert"><p>{inventory.error || dictionary.error}</p><button type="button" onClick={reload}>Try again</button></div>;
  }
  const notice = dictionary.errors.length > 0 && <p className="ontology-dashboard-notice" role="status">
    {dictionary.errors.length} ontology {dictionary.errors.length === 1 ? 'file could' : 'files could'} not be read. Counts reflect the loaded data. <button type="button" onClick={reload}>Retry</button></p>;

  if (filePath) {
    const tile = scopedTiles.find(item => item.path === filePath);
    return <OntologyDetailPage workspaceId={workspaceId} tile={tile} record={records.find(item => item.path === filePath)} meta={inventory.meta.get(filePath)}
      terms={workspaceTerms} ontologies={ontologies} onReload={reload} />;
  }
  // The server's counts of the listed ontologies (the read model, #1737): how old the oldest is.
  const computedAt = oldestComputedAt(shown);
  const computed = computedNote(computedAt);
  const kpis = ontologiesKpis(shown);
  const open = (record: OntologyRecord) => router.push(`?${dashboardRoute(query, record.path)}`, { scroll: false });
  return <div className="ontology-page">
    <main className="ontology-page-body" aria-label="Ontologies">
      <PageHeader title="Ontology" description="The workspace's vocabulary: open an ontology to explore its types"
        badge={ontologiesBadge(shown.length)}
        actions={onNewOntology ? <Button size="sm" onClick={onNewOntology}><Plus size={14} aria-hidden="true" />New ontology</Button> : undefined} />
      {notice}
      {shown.length > 0 && <div className="ontology-overview-kpis" role="group" aria-label="Ontology figures" data-testid="ontologies-kpis">
        <KpiCard label="Ontologies" value={number(kpis.ontologies)} icon={BookOpen} hint={`${number(kpis.modules)} ${kpis.modules === 1 ? 'module' : 'modules'}`} />
        <KpiCard label="Classes" value={number(kpis.classes)} icon={Shapes}
          hint={computed ? <span data-testid="ontologies-computed-at" title={computedAt ?? undefined}>{computed}</span> : 'Declared in the ontologies listed'} />
        <KpiCard label="Properties" value={number(kpis.properties)} icon={Link2} hint="Object, data and annotation" />
        <KpiCard label="Individuals" value={number(kpis.individuals)} icon={Boxes} hint="Named instances" />
      </div>}
      <OntologiesDatabase workspaceId={workspaceId} records={shown} total={tiles.length} countLabel={countLabel} onOpen={open}
        emptyHint="No ontology is offered to this workspace yet: an administrator gives them in Settings › Ontologies." />
    </main>
  </div>;
}
