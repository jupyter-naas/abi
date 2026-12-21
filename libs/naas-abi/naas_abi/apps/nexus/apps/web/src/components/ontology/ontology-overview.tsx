'use client';

/**
 * The Ontology page, Datasets-style (#1719). Without an open ontology: the header (title,
 * subtitle, "N ontologies" after the sidebar's filters, "New ontology" when the page gives
 * one), the figures of the ontologies listed (KPIs), then the ontologies as a database. With
 * one (`dashboardFile`): its detail page.
 */
import { useMemo } from 'react';
import { useFormatter, useTranslations } from 'next-intl';
import { useRouter, useSearchParams } from 'next/navigation';
import { Loader2, Plus } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { KpiCard } from '@/components/ui/kpi-card';
import { PageHeader } from '@/components/ui/page-header';
import { useText } from '@/i18n/message';
import { useWorkspaceStore } from '@/stores/workspace';
import { useOntologyStore } from '@/stores/ontology';
import { useOntologyDictionaryStore } from '@/stores/ontology-dictionary';
import { buildOntologyDashboard, dashboardOntologies, dashboardRestrictions, dashboardRoute, isPseudoKind } from '@/lib/ontology-dashboard';
import { systemOntologyPaths } from '@/lib/ontology-system-filter';
import { dictionaryFiles } from '@/lib/ontology-file-filter';
import { dictionaryFilters, ontologyBrowser } from '@/lib/ontology-navigation';
import type { DictionaryTerm } from '@/lib/ontology-dictionary-tree';
import { ontologiesBadge, ontologiesKpis, ontologyRecords, type OntologyRecord } from '@/lib/ontology-page';
import { OntologiesDatabase } from './ontologies-database';
import { OntologyDetailPage } from './ontology-detail-page';
import { useOntologyInventory } from './use-ontology-inventory';
import './ontology-dashboard.css';
import './ontology-page.css';

const EMPTY_TERMS: DictionaryTerm[] = [];

/** The OWL name under a figure; the reference's definition shows while the pointer is on it. */
function KpiDefinition({ term, definition }: { term: string; definition: string }) {
  return <span className="ontology-kpi-def" tabIndex={0}>
    {term}
    <span className="ontology-kpi-def-long" role="tooltip">{definition}</span>
  </span>;
}

/** The figures over the ontologies listed: the OWL name under each, its definition (`ontology.owl`). */
const OVERVIEW_FIGURES = [
  { id: 'ontologies', owl: 'OWL:Ontologies', count: 'ontologies' },
  { id: 'classes', owl: 'OWL:Classes', count: 'classes' },
  { id: 'objectProperties', owl: 'OWL:ObjectProperties', count: 'objectProperties' },
  { id: 'dataProperties', owl: 'OWL:DatatypeProperties', count: 'dataProperties' },
  { id: 'annotationProperties', owl: 'OWL:AnnotationProperties', count: 'annotationProperties' },
  { id: 'restrictions', owl: 'OWL:Restrictions', count: 'restrictions' },
] as const;

export function OntologyOverview({ onNewOntology }: {
  /** Given, "New ontology" shows at the top right (S4, #1718); hidden until then. */
  onNewOntology?: () => void;
}) {
  const t = useTranslations('ontology.overview');
  const tOwl = useTranslations('ontology.owl');
  const tc = useTranslations('common');
  const text = useText();
  const format = useFormatter();
  const number = (value: number) => format.number(value);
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
  const countOf = (record: OntologyRecord) => kind === 'ontology' ? dashboardOntologies(ontologies, [record.path]).length
    : kind === 'restriction' ? restrictionCounts.get(record.path) || 0
    : kind === 'all' ? record.tile.terms.length : record.tile.terms.filter(term => kinds.includes(term.type)).length;
  const shown = kind === 'all' ? records : records.filter(record => record.failed || countOf(record) > 0);

  const filePath = params.get('dashboardFile');
  const reload = () => { reloadInventory(); if (workspaceId) void dictionary.load(workspaceId, revision, true); };

  if (!inventory || inventory.loading || dictionary.loading || !loaded) {
    return <div className="ontology-dashboard-state" role="status"><Loader2 size={16} className="animate-spin" />{t('loading')}</div>;
  }
  if (inventory.error || dictionary.error) {
    return <div className="ontology-dashboard-state" role="alert"><p>{inventory.error || dictionary.error}</p><button type="button" onClick={reload}>{tc('tryAgain')}</button></div>;
  }
  const notice = dictionary.errors.length > 0 && <p className="ontology-dashboard-notice" role="status">
    {t('unreadFiles', { count: dictionary.errors.length })} <button type="button" onClick={reload}>{tc('retry')}</button></p>;

  if (filePath) {
    const tile = scopedTiles.find(item => item.path === filePath);
    return <OntologyDetailPage workspaceId={workspaceId} tile={tile} record={records.find(item => item.path === filePath)} meta={inventory.meta.get(filePath)}
      terms={workspaceTerms} ontologies={ontologies} onReload={reload} />;
  }
  const kpis = ontologiesKpis(shown, workspaceTerms);
  const open = (record: OntologyRecord) => router.push(`?${dashboardRoute(query, record.path)}`, { scroll: false });
  return <div className="ontology-page">
    <main className="ontology-page-body" aria-label={tc('ontologies')}>
      <PageHeader title={tc('ontology')} description={t('description')}
        badge={text(ontologiesBadge(shown.length))}
        actions={onNewOntology ? <Button size="sm" onClick={onNewOntology}><Plus size={14} aria-hidden="true" />{t('newOntology')}</Button> : undefined} />
      {notice}
      {shown.length > 0 && <div className="ontology-overview-kpis ontology-overview-kpis-row" role="group" aria-label={t('figures')} data-testid="ontologies-kpis">
        {OVERVIEW_FIGURES.map(({ id, owl, count }) => (
          <KpiCard key={id} className="ontology-kpi-card" label={tOwl(`${id}.label`)} value={number(kpis[count])} hint={<KpiDefinition term={owl} definition={tOwl(`${id}.definition`)} />} />
        ))}
      </div>}
      <OntologiesDatabase workspaceId={workspaceId} records={shown} total={tiles.length} onOpen={open}
        emptyHint={t('emptyHint')} />
    </main>
  </div>;
}
